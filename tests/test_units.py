"""Unit tests that need no running CUPS."""

import os
import re
import struct
import sys
import tempfile
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import ipp, winscript  # noqa: E402
from app.cups import (Cups, CupsError, parse_lpinfo, ppd_choices,  # noqa: E402
                      ppd_default_args, ppd_to_ipp, ppdize, search_drivers)
from app.i18n import AppError, pick_lang, tr  # noqa: E402
from app.device import DeviceError, markers, normalize_host, split_host_port  # noqa: E402


# --- IPP ---------------------------------------------------------------------

def test_ipp_roundtrip_request_layout():
    data = ipp.encode_request(ipp.OP_GET_PRINTER_ATTRIBUTES, 7, [
        (ipp.TAG_CHARSET, "attributes-charset", "utf-8"),
        (ipp.TAG_KEYWORD, "requested-attributes", ["a", "b"]),
    ])
    assert data[:8] == struct.pack(">BBHI", 2, 0, ipp.OP_GET_PRINTER_ATTRIBUTES, 7)
    assert data[8] == ipp.TAG_OPERATION
    assert data[-1] == ipp.TAG_END
    # the second value has an empty name
    assert b"\x44\x00\x00\x00\x01b" in data


def _resp(groups):
    out = bytearray(struct.pack(">BBHI", 2, 0, 0x0000, 1))
    for gtag, attrs in groups:
        out.append(gtag)
        for vtag, name, val in attrs:
            n = name.encode()
            out += bytes([vtag]) + struct.pack(">H", len(n)) + n + struct.pack(">H", len(val)) + val
    out.append(ipp.TAG_END)
    return bytes(out)


def test_ipp_decode_multivalue_and_types():
    data = _resp([(ipp.TAG_PRINTER, [
        (ipp.TAG_NAME, "marker-names", b"Schwarz"),
        (ipp.TAG_NAME, "", b"Cyan"),
        (ipp.TAG_INTEGER, "marker-levels", struct.pack(">i", 80)),
        (ipp.TAG_INTEGER, "", struct.pack(">i", -3)),
        (ipp.TAG_BOOLEAN, "color-supported", b"\x01"),
        (ipp.TAG_ENUM, "printer-state", struct.pack(">i", 3)),
    ])])
    r = ipp.decode_response(data)
    pa = r.first(ipp.TAG_PRINTER)
    assert pa["marker-names"] == ["Schwarz", "Cyan"]
    assert pa["marker-levels"] == [80, -3]
    assert pa["color-supported"] is True
    assert pa["printer-state"] == 3


def test_ipp_decode_truncated_raises():
    data = _resp([(ipp.TAG_PRINTER, [(ipp.TAG_NAME, "x", b"abc")])])
    with pytest.raises(ipp.IppError):
        ipp.decode_response(data[:-6])


def test_ipp_collection():
    out = bytearray(struct.pack(">BBHI", 2, 0, 0, 1))
    out.append(ipp.TAG_PRINTER)
    out += bytes([ipp.TAG_BEGIN_COLLECTION]) + struct.pack(">H", 9) + b"media-col" + struct.pack(">H", 0)
    out += bytes([ipp.TAG_MEMBERNAME]) + struct.pack(">H", 0) + struct.pack(">H", 10) + b"media-type"
    out += bytes([ipp.TAG_KEYWORD]) + struct.pack(">H", 0) + struct.pack(">H", 10) + b"stationery"
    out += bytes([ipp.TAG_END_COLLECTION]) + struct.pack(">H", 0) + struct.pack(">H", 0)
    out.append(ipp.TAG_END)
    pa = ipp.decode_response(bytes(out)).first(ipp.TAG_PRINTER)
    assert pa["media-col"] == {"media-type": "stationery"}


# --- devices ------------------------------------------------------------------

@pytest.mark.parametrize("text,expected", [
    ("192.168.1.5", ("192.168.1.5", None)),
    ("printer:8631", ("printer", 8631)),
    ("[fe80::1]:631", ("fe80::1", 631)),
    ("fe80::1", ("fe80::1", None)),
])
def test_split_host_port(text, expected):
    assert split_host_port(text) == expected


@pytest.mark.parametrize("bad", ["", "a b", "x;rm", "http://x", "-x", "a..b", "x:99999"])
def test_bad_hosts(bad):
    with pytest.raises(DeviceError):
        h, _ = split_host_port(bad)
        normalize_host(h)


def test_markers_mapping():
    m = markers({"marker-names": ["K", "C"], "marker-levels": [5, -1], "marker-colors": ["#000000", "none"],
                 "marker-types": ["toner", "toner"], "marker-low-levels": [10, 10]})
    assert m[0]["level"] == 5 and m[0]["color"] == "#000000"
    assert m[1]["level"] == -1 and m[1]["color"] == ""


# --- PPD mapping -------------------------------------------------------------

PPD = """*PPD-Adobe: "4.3"
*OpenUI *PageSize: PickOne
*DefaultPageSize: Letter
*PageSize Letter/US Letter: ""
*PageSize A4/A4: ""
*CloseUI: *PageSize
*OpenUI *InputSlot: PickOne
*DefaultInputSlot: Tray1
*InputSlot Auto/Automatic: ""
*InputSlot Tray1/Tray 1: ""
*InputSlot Tray2/Tray 2: ""
*InputSlot ByPassTray/Multipurpose: ""
*CloseUI: *InputSlot
*OpenUI *ColorModel: PickOne
*DefaultColorModel: RGB
*ColorModel RGB/Color: ""
*ColorModel Gray/Grayscale: ""
*CloseUI: *ColorModel
*OpenUI *Duplex: PickOne
*DefaultDuplex: None
*Duplex None/Off: ""
*Duplex DuplexNoTumble/Long: ""
*Duplex DuplexTumble/Short: ""
*CloseUI: *Duplex
"""


def test_ppdize():
    assert ppdize("by-pass-tray") == "ByPassTray"
    assert ppdize("tray-2") == "Tray2"
    assert ppdize("main") == "Main"


def test_ppd_default_args_maps_all():
    args, skipped = ppd_default_args(ppd_choices(PPD), {
        "sides": "two-sided-long-edge", "print-color-mode": "monochrome",
        "media-source": "tray-2", "media": "iso_a4_210x297mm"})
    assert skipped == []
    assert "Duplex=DuplexNoTumble" in args
    assert "ColorModel=Gray" in args and "print-color-mode-default=monochrome" in args
    assert "InputSlot=Tray2" in args
    assert "PageSize=A4" in args


def test_ppd_default_args_skips_unknown():
    args, skipped = ppd_default_args(ppd_choices(PPD), {"media-source": "tray-9", "media": "iso_a3_297x420mm"})
    assert args == [] and sorted(skipped) == ["media", "media-source"]


def test_ppd_to_ipp():
    defaults, choices = ppd_to_ipp(PPD)
    assert defaults == {"media": "na_letter_8.5x11in", "media-source": "tray-1",
                        "print-color-mode": "color", "sides": "one-sided"}
    assert choices["media-source"] == ["auto", "tray-1", "tray-2", "by-pass-tray"]


# --- input for lpadmin ---------------------------------------------------------

@pytest.mark.parametrize("name,display,loc", [
    ("a b", "x", ""), ("-x", "x", ""), ("ok", "-rm", ""), ("ok", "x'y", ""),
    ("ok", "x\\y", ""), ("ok", "x,y", ""), ("ok", "x", "a\nb"), ("ok", "", ""),
])
def test_validate_rejects(name, display, loc):
    with pytest.raises(CupsError):
        Cups.validate(name, display, loc)


def test_validate_accepts_umlauts():
    Cups.validate("Kyocera-Fach2", "Kyocera Büro (Fach 2) & Co", "Raum 2.14, EG")


# --- PowerShell ---------------------------------------------------------------

def test_ps_quote_escapes_all_single_quotes():
    assert winscript.ps_quote("a'b") == "'a''b'"
    assert winscript.ps_quote("a\u2019b") == "('' + 'a' + [char]0x2019 + 'b')"
    assert winscript.ps_quote("x\ny") == "'xy'"


def test_safe_title_blocks_comment_escape():
    assert "#>" not in winscript.safe_title("Test #> Remove-Item C:\\ <#")


def test_machine_script_contains_printers():
    s = winscript.machine_script("Verwaltung", "druck.local", [
        {"name": "Büro", "url": "http://druck.local:631/printers/Buero", "location": "EG"}], True)
    assert "@{ Name = ('' + 'B' + [char]0x00FC + 'ro'); Url = 'http://druck.local:631/printers/Buero'; Location = 'EG'; Version = ''; Groups = @() }" in s
    assert "$RemoveUnlisted = $true" in s
    assert "-MethodName AddByAdaptivePort -Arguments $NewPrinter" in s
    de = winscript.machine_script("Verwaltung", "druck.local", [{"name": "x", "url": "u"}], False, "de")
    assert "verteilung.log" in de and "$RemoveUnlisted = $false" in de


def test_machine_script_sets_a_read_again_printer_up_anew():
    s = winscript.machine_script("Lehre", "druck.local", [
        {"name": "Seminar", "url": "http://druck.local:631/printers/s", "location": "", "generation": 3},
        {"name": "Flur", "url": "http://druck.local:631/printers/f", "location": "", "generation": 1}], False)
    assert "Url = 'http://druck.local:631/printers/s'; Location = ''; Version = '3'; Groups = @() }" in s
    # version 1 is left out: the entry stays "<marker> | <url>", as written by earlier scripts
    assert "Url = 'http://druck.local:631/printers/f'; Location = ''; Version = ''; Groups = @() }" in s
    assert '$Entry = "$Marker | $($p.Url)"\n    if ($p.Version) { $Entry = "$Entry | $($p.Version)" }' in s


def test_printer_version_counts_and_follows_renames(tmp_path):
    from app.db import Database
    db = Database(str(tmp_path / "t.db"))
    assert db.queue_generation("seminar") == 1
    db.set_queue_meta("seminar", "everywhere", 1)
    db.set_queue_generation("seminar", 2)
    db.set_queue_meta("seminar", "postscript", 2)            # driver info does not reset it
    assert db.queue_generation("seminar") == 2
    db.rename_queue("seminar", "s2")
    assert db.queue_generation("s2") == 2 and db.queue_generation("seminar") == 1
    db.set_queue_generation("neu", 0)                          # never below 1; row created if missing
    assert db.queue_generation("neu") == 1 and db.queue_meta("neu")["driver"] == ""


def test_client_url_ipv6():
    assert winscript.client_url("fe80::1", 631, "X") == "http://[fe80::1]:631/printers/X"


# --- authentication ----------------------------------------------------------------

def test_password_hash_and_session_flow():
    from app.auth import Auth, hash_password, verify_password
    from app.config import load
    from app.db import Database
    h = hash_password("richtig-langes-passwort")
    assert verify_password("richtig-langes-passwort", h)
    assert not verify_password("falsch", h)
    with tempfile.TemporaryDirectory() as d:
        os.environ["SPOOLCENTER_DATA"] = d
        cfg = load()
        db = Database(os.path.join(d, "t.db"))
        auth = Auth(db, cfg)
        code = auth.ensure_setup_code()
        assert code and auth.setup_required()
        with pytest.raises(AppError) as e:
            auth.complete_setup("wrong", "admin", "x" * 12)
        assert e.value.key == "setup_code_wrong"
        with pytest.raises(AppError):
            auth.complete_setup(code, "admin", "short")
        auth.complete_setup(code, "admin", "x" * 12)
        assert not auth.setup_required()
        with pytest.raises(AppError) as e:
            auth.complete_setup(code, "admin2", "y" * 12)  # only once
        assert e.value.key == "setup_done"
        assert auth.authenticate("admin", "x" * 12) == ("local", "admin")
        assert auth.authenticate("ADMIN", "x" * 12) == ("local", "admin")
        assert auth.authenticate("admin", "y" * 12) is None
        assert auth.authenticate("admin", "") is None
        tok, s = auth.create_session("admin", "local")
        assert auth.get_session(tok).csrf == s.csrf
        auth.destroy_session(tok)
        assert auth.get_session(tok) is None


def test_rate_limiter_locks():
    from app.auth import RateLimiter
    rl = RateLimiter()
    for _ in range(5):
        rl.fail("ip:x")
    assert rl.retry_after("ip:x") > 0
    rl.success("ip:x")
    assert rl.retry_after("ip:x") == 0


def test_ldap_refuses_empty_password_and_plaintext():
    from app.auth import ldap_authenticate
    from app.config import load
    os.environ.update(LDAP_URL="ldap://dc.example", LDAP_BASE_DN="DC=x", LDAP_ADMIN_GROUP="CN=g", LDAP_DOMAIN="x")
    try:
        cfg = load()
        assert ldap_authenticate(cfg, "user", "") is False
        assert ldap_authenticate(cfg, "user", "secret") is False  # ldap:// ohne StartTLS
    finally:
        for k in ("LDAP_URL", "LDAP_BASE_DN", "LDAP_ADMIN_GROUP", "LDAP_DOMAIN"):
            os.environ.pop(k, None)


# --- drivers ------------------------------------------------------------------

LPINFO = """everywhere IPP Everywhere
raw Raw Queue
drv:///sample.drv/laserjet.ppd HP LaserJet Series PCL 4/5
drv:///hpcups.drv/hp-laserjet_1320.ppd HP LaserJet 1320 Series, hpcups 3.23.12
drv:///hpcups.drv/hp-laserjet_1320n.ppd HP LaserJet 1320n, hpcups 3.23.12
lsb/usr/cupsfilters/Generic-PDF_Printer-PDF.ppd Generic PDF Printer
-bad name with dash
"""


def test_parse_lpinfo_skips_special_and_bad():
    names = [n for n, _ in parse_lpinfo(LPINFO)]
    assert "everywhere" not in names and "raw" not in names
    assert "drv:///hpcups.drv/hp-laserjet_1320.ppd" in names
    assert not any(n.startswith("-") for n in names)


def test_search_drivers_prefers_hpcups():
    res = search_drivers(parse_lpinfo(LPINFO), "laserjet 1320")
    assert res[0]["ppd"] == "drv:///hpcups.drv/hp-laserjet_1320.ppd"
    assert len(res) == 2
    assert search_drivers(parse_lpinfo(LPINFO), "") == []


def test_model_driver_must_be_installed():
    c = Cups("/nonexistent")
    c._drivers = parse_lpinfo(LPINFO)
    c._drivers_at = 10 ** 12  # treat the cache as fresh
    assert c._model_arg("model", "drv:///hpcups.drv/hp-laserjet_1320.ppd", "socket://x") == \
        "drv:///hpcups.drv/hp-laserjet_1320.ppd"
    with pytest.raises(CupsError):
        c._model_arg("model", "drv:///evil.ppd", "socket://x")
    with pytest.raises(CupsError):
        c._model_arg("model", "-m everywhere", "socket://x")
    with pytest.raises(CupsError):
        c._model_arg("everywhere", "", "socket://x")


# --- translations ---------------------------------------------------------------

def test_translations():
    assert pick_lang("de", "en-US") == "de"
    assert pick_lang(None, "de-DE,de;q=0.9,en;q=0.8") == "de"
    assert pick_lang(None, "fr-FR") == "en"
    assert pick_lang("xx", None) == "en"
    assert tr("too_many_attempts", "de", seconds=5) == "Zu viele Versuche. Bitte 5 Sekunden warten."
    assert AppError("password_short", n=12).text("en").startswith("The password must be at least 12")
    assert AppError("tool_failed", raw="lpadmin said no").text("de") == "lpadmin said no"


# --- license / source link (AGPL section 13) ------------------------------------

def test_source_url_only_plain_http_links():
    from app.config import DEFAULT_SOURCE_URL, _source_url
    assert _source_url("https://git.example.org/me/spoolcenter") == "https://git.example.org/me/spoolcenter"
    assert _source_url("") == DEFAULT_SOURCE_URL
    assert _source_url("javascript:alert(1)") == DEFAULT_SOURCE_URL
    assert _source_url('https://x.example/"><script>') == DEFAULT_SOURCE_URL


# --- host names of print clients ---------------------------------------------------

def test_cups_ipv6_address_is_made_readable():
    from app import hostnames
    assert hostnames.display_address("[v1.fe80::1c45:19ee:f181:77bd+eth0]") == "fe80::1c45:19ee:f181:77bd%eth0"
    assert hostnames.display_address("192.0.2.10") == "192.0.2.10"
    addr, _ = hostnames.normalize("[v1.fe80::1+nosuchif0]")
    assert addr == "fe80::1"


def test_hostnames_names_loopback_and_cache(monkeypatch):
    from app import hostnames
    calls = []

    def fake(sa, flags):
        calls.append(sa)
        return ("pc-0001.firma.local.", "0")
    monkeypatch.setattr(hostnames.socket, "getnameinfo", fake)
    hostnames._cache.clear()
    res = hostnames.resolve_many(["192.0.2.10", "127.0.0.1", "localhost", "192.0.2.10"])
    assert res == {"192.0.2.10": "pc-0001.firma.local", "127.0.0.1": "localhost", "localhost": "localhost"}
    hostnames.resolve_many(["192.0.2.10"])
    assert len(calls) == 1  # cached


def test_hostnames_rejects_odd_names(monkeypatch):
    from app import hostnames
    monkeypatch.setattr(hostnames.socket, "getnameinfo", lambda sa, flags: ("<script>", "0"))
    hostnames._cache.clear()
    assert hostnames.resolve_many(["192.0.2.11"]) == {"192.0.2.11": ""}


def test_index_links_assets_with_content_hash():
    from app import main
    html = main.INDEX_HTML
    assert "@ASSETS@" not in html
    assert re.search(r'app\.css\?v=[0-9a-f]{12}"', html) and re.search(r'app\.js\?v=[0-9a-f]{12}"', html)


def test_windows_scripts_avoid_logged_modules_and_com():
    # Get-/Remove-Printer load the generated PrintManagement module (PowerShell logs it as event 4104
    # warnings at every start); COM objects are blocked in Constrained Language Mode
    m = winscript.machine_script("Office", "druck.local", [{"name": "Office", "url": "http://x:631/printers/o"}], True)
    u = winscript.default_printer_script("Office", "Office")
    for s in (m, u):
        assert "Get-Printer" not in s and "Remove-Printer" not in s and "ComObject" not in s
    assert "Add-Printer" not in m
    # Add-Printer -IppURL maps to MSFT_Printer.AddByAdaptivePort (PrintManagement\MSFT_Printer_v1.0.cdxml)
    assert ("-ClassName MSFT_Printer -MethodName AddByAdaptivePort" in m and "Name = $Name; IppURL = $Url" in m
            and "Add-SpoolPrinter $p.Name $p.Url $p.Location" in m)
    assert "Get-CimInstance -ClassName Win32_Printer" in m and "Remove-CimInstance" in m
    assert "Invoke-CimMethod -MethodName SetDefaultPrinter" in u


def test_remove_error_names_the_printer_not_the_error_record():
    # inside catch, $_ is the error record - the printer name has to come from the loop variable
    m = winscript.machine_script("Office", "druck.local", [{"name": "A", "url": "u"}], True, "de")
    tail = m[m.index("if ($RemoveUnlisted)"):]
    assert "foreach ($OldName in" in tail and "$($_.Name)" not in tail
    # "$OldName:" would be read as a scope-qualified variable
    assert "$OldName:" not in tail


def test_windows_script_recognises_its_printers_by_registry_not_comment():
    # Windows replaces the comment of an IPP printer with data from the printer (seen on Windows 11:
    # comment = printer name), so the second run reported "does not belong to Spool Center"
    m = winscript.machine_script("Office", "192.0.2.5", [{"name": "A", "url": "http://s:631/printers/A"}], True)
    assert "$_.Comment" not in m and "Comment =" not in m
    assert "$Key = 'HKLM:\\SOFTWARE\\SpoolCenter\\Printers'" in m
    assert "$Sub = New-Item -Path $Key -Name $p.Name -Force" in m
    assert "New-ItemProperty -LiteralPath $Sub.PSPath -Name Entry -Value $Entry -PropertyType String -Force" in m
    # recorded only after Windows really created the printer
    assert m.index("throw \"Windows did not create the printer\"") < m.index("New-ItemProperty -LiteralPath $Sub.PSPath")
    assert "Remove-Item -LiteralPath (Join-Path $Key $OldName) -Recurse" in m
    # same rules as before: unknown printers stay untouched, an own printer that vanished comes back
    assert 'if (-not $Ours)' in m and "} elseif ($Ours) {" in m


def test_windows_scripts_avoid_select_first():
    # Select-Object -First stops the pipeline with an internal exception, which PowerShell logs as
    # an error (event 4100) although nothing failed
    m = winscript.machine_script("Office", "druck.local", [{"name": "A", "url": "u"}], True)
    u = winscript.default_printer_script("Office", "A")
    for s in (m, u):
        assert "Select-Object" not in s
    assert "$existing = @($Installed | Where-Object { $_.Name -eq $p.Name })[0]" in m


def test_windows_script_reads_registry_without_logged_errors():
    # Get-ItemPropertyValue throws a terminating error for a missing value even with
    # -ErrorAction SilentlyContinue (event 4100); "$obj.$name" and the word "Properties" are rated
    # as suspicious - so one key per printer with the fixed value name "Entry"
    m = winscript.machine_script("Office", "192.0.2.5", [{"name": "A", "url": "u", "groups": ["GG-A"]}], True)
    assert "Get-ItemPropertyValue" not in m and "Properties" not in m and ".Property" not in m
    assert ("Get-ItemProperty -LiteralPath $Sub.PSPath -Name Entry -ErrorAction SilentlyContinue).Entry"
            in m)
    assert not re.search(r"\.\$[A-Za-z(]", m.replace('"', "'"))  # no member named through a variable


def test_cups_runs_only_known_programs(monkeypatch):
    # the program comes from a fixed list (executable=), never from the argument list
    from app import cups as cups_mod
    seen = {}

    def fake_run(args, executable=None, **kw):
        seen.update(args=args, executable=executable)
        return SimpleNamespace(returncode=0, stdout="ok", stderr="")
    monkeypatch.setattr(cups_mod.subprocess, "run", fake_run)
    c = Cups("/tmp/none.sock")
    assert c._run(["lpadmin", "-x", "q"]) == "ok"
    assert seen["executable"] == cups_mod.TOOLS["lpadmin"] and seen["args"][0] == "lpadmin"
    with pytest.raises(CupsError) as e:
        c._run(["/bin/sh", "-c", "id"])
    assert e.value.key == "tool_missing"


# --- renaming a queue ---

class _RenameCups(Cups):
    """Cups with a fake queue list; records the commands instead of running them."""

    def __init__(self, queues, ppd=b"*PPD-Adobe: \"4.3\"\n*ModelName: \"Gr\xfcn 1\"\n"):
        super().__init__("/tmp/none.sock")
        self.queues, self.ppd, self.calls, self.ppd_file = queues, ppd, [], ""

    def printers(self):
        return [dict(q) for q in self.queues]

    def get_ppd_bytes(self, name):
        return self.ppd

    def _run(self, args, timeout=30):
        self.calls.append(list(args))
        if args[0] == "lpadmin" and args[2] not in [q["name"] for q in self.queues] and "-v" in args:
            if "-P" in args and self.ppd_file:  # the copied description exists while lpadmin runs
                assert args[args.index("-P") + 1] == self.ppd_file
                with open(self.ppd_file, "rb") as f:
                    assert f.read() == self.ppd  # byte for byte, also when it is not UTF-8
            self.queues.append({**self.queues[0], "name": args[2]})
        if args[0] == "lpadmin" and args[1] == "-x":
            self.queues = [q for q in self.queues if q["name"] != args[2]]
        return ""


def _queue(name, **kw):
    q = {"name": name, "display": "Seminarraum 2", "location": "Raum 2", "device_uri": "socket://192.0.2.50:9100",
         "shared": True, "accepting": True, "state": "idle", "queued": 0}
    q.update(kw)
    return q


def test_rename_copies_the_queue_moves_jobs_and_keeps_its_state(tmp_path, monkeypatch):
    from app import cups as cups_mod
    c = _RenameCups([_queue("seminar", accepting=False, state="stopped", queued=2)])
    c.ppd_file = str(tmp_path / "copy.ppd")
    monkeypatch.setattr(cups_mod.tempfile, "mkstemp",
                        lambda **kw: (os.open(c.ppd_file, os.O_WRONLY | os.O_CREAT, 0o600), c.ppd_file))
    c.rename("seminar", "s-seminar2")
    create = c.calls[0]
    assert create[:3] == ["lpadmin", "-p", "s-seminar2"] and create[-1] == "-E"
    assert create[create.index("-v") + 1] == "socket://192.0.2.50:9100" and "-P" in create
    assert create[create.index("-D") + 1] == "Seminarraum 2" and "printer-is-shared=true" in create
    assert create[create.index("-P") + 1] == c.ppd_file and not (tmp_path / "copy.ppd").exists()  # copy removed
    assert c.calls[1:] == [["cupsreject", "s-seminar2"], ["cupsreject", "seminar"], ["lpmove", "seminar", "s-seminar2"],
                           ["cupsdisable", "s-seminar2"], ["lpadmin", "-x", "seminar"]]
    assert [q["name"] for q in c.queues] == ["s-seminar2"]


def test_rename_moves_jobs_also_when_none_were_waiting_at_first():
    # a job sent to the old name while the new queue is being created must not be cancelled with it
    c = _RenameCups([_queue("flur", queued=0)])
    c.rename("flur", "flur-eg")
    assert c.calls[1:] == [["cupsreject", "flur"], ["lpmove", "flur", "flur-eg"], ["lpadmin", "-x", "flur"]]


def test_rename_raw_queue_case_only_and_refusals():
    c = _RenameCups([_queue("rawq")], ppd=None)
    c.rename("rawq", "RawQ")                                             # case only: over a detour
    names = [a[2] for a in c.calls if a[:2] == ["lpadmin", "-p"]]
    assert names == ["RawQ-renaming", "RawQ"] and all("raw" in a for a in c.calls if a[:2] == ["lpadmin", "-p"])
    assert [q["name"] for q in c.queues] == ["RawQ"]
    c = _RenameCups([_queue("a"), _queue("b")])
    with pytest.raises(CupsError) as e:
        c.rename("a", "B")
    assert e.value.key == "queue_exists"
    for bad in ("bad name", "-x", "a/b", ""):
        with pytest.raises(CupsError):
            c.rename("a", bad)
    assert c.calls == []


def test_rename_removes_a_half_created_queue():
    class Failing(_RenameCups):
        def _run(self, args, timeout=30):
            if args[:3] == ["lpadmin", "-p", "new"]:
                self.queues.append({**self.queues[0], "name": "new"})
                raise CupsError("tool_failed")
            return super()._run(args, timeout)
    c = Failing([_queue("old")])
    with pytest.raises(CupsError):
        c.rename("old", "new")
    assert [q["name"] for q in c.queues] == ["old"]


def test_rename_updates_driver_info_and_templates(tmp_path):
    from app.db import Database
    db = Database(str(tmp_path / "t.db"))
    db.set_queue_meta("seminar", "postscript", 1, "Lexmark MB2236adw")
    t1 = db.save_template(None, "Lehre", {"printers": ["seminar", "flur"], "default": "seminar", "remove_unlisted": True})
    t2 = db.save_template(None, "Andere", {"printers": ["flur"], "default": "", "remove_unlisted": False})
    db.rename_queue("seminar", "s-seminar2")
    assert db.queue_meta("seminar") is None and db.queue_meta("s-seminar2")["model"] == "Lexmark MB2236adw"
    ts = {t["id"]: t for t in db.templates()}
    assert ts[t1]["printers"] == ["s-seminar2", "flur"] and ts[t1]["default"] == "s-seminar2"
    assert ts[t1]["remove_unlisted"] is True and ts[t1]["name"] == "Lehre"
    assert ts[t2] == {"id": t2, "name": "Andere", "printers": ["flur"], "default": "", "remove_unlisted": False}


def test_overview_defaults_are_read_once_per_configuration(tmp_path, monkeypatch):
    from app import main
    from app.db import Database
    monkeypatch.setattr(main, "DB", Database(str(tmp_path / "t.db")))
    monkeypatch.setattr(main, "_defaults_cache", {})
    calls = []

    def options(name):
        calls.append(name)
        return {"defaults": {"sides": "two-sided-long-edge"}, "choices": {}}
    monkeypatch.setattr(main.CUPS, "options", options)
    assert main.queue_defaults("seminar") == {"sides": "two-sided-long-edge"}
    assert main.queue_defaults("seminar") == {"sides": "two-sided-long-edge"} and calls == ["seminar"]
    main.config_changed()                          # e.g. a default was changed: read again
    main.queue_defaults("seminar")
    assert calls == ["seminar", "seminar"]

    def broken(name):
        raise CupsError("cups_unreachable")
    monkeypatch.setattr(main.CUPS, "options", broken)
    main.config_changed()
    assert main.queue_defaults("seminar") == {"sides": "two-sided-long-edge"}  # last known values
    assert main.queue_defaults("unknown") == {}


# --- device ID for Windows ---

GENERIC = ('*PPD-Adobe: "4.3"\n*Manufacturer: "Generic"\n*ModelName: "Generic PostScript Printer"\n'
           '*1284DeviceID: "CMD:PS;"\n*NickName: "Generic PostScript Printer"\n*DefaultDuplex: None\n')


def test_device_id_gets_manufacturer_and_model():
    from app.cups import complete_device_id
    out = complete_device_id(GENERIC)
    assert '*1284DeviceID: "MFG:Generic;MDL:PostScript Printer;CMD:PS;"\n' in out
    assert out.count("1284DeviceID") == 1 and out.replace(
        '"MFG:Generic;MDL:PostScript Printer;CMD:PS;"', '"CMD:PS;"') == GENERIC  # nothing else changes
    assert complete_device_id(out) is None                                        # once is enough


def test_device_id_complete_ones_stay_and_missing_line_is_added():
    from app.cups import complete_device_id
    full = '*PPD-Adobe: "4.3"\n*ModelName: "Lexmark MB2236"\n*1284DeviceID: "MANUFACTURER:Lexmark;MODEL:MB2236;"\n'
    assert complete_device_id(full) is None
    no_line = '*PPD-Adobe: "4.3"\r\n*ModelName: "Lexmark MB2236"\r\n*NickName: "x"\r\n'
    out = complete_device_id(no_line)
    assert out.splitlines(keepends=True)[2] == '*1284DeviceID: "MFG:Lexmark;MDL:MB2236;"\r\n'
    # only the model missing: the manufacturer that is there stays, other fields keep their order
    part = '*Manufacturer: "HP"\n*ModelName: "HP LaserJet 4000"\n*1284DeviceID: "MFG:Hewlett-Packard;CMD:PJL,PCL;CLS:PRINTER;"\n'
    assert '"MFG:Hewlett-Packard;MDL:LaserJet 4000;CMD:PJL,PCL;CLS:PRINTER;"' in complete_device_id(part)


def test_device_id_values_are_cleaned_and_odd_files_left_alone():
    from app.cups import complete_device_id
    odd = '*ModelName: "Brand; X:1\tY"\n'
    assert '*1284DeviceID: "MFG:Brand;MDL:X 1 Y;"' in complete_device_id(odd)
    assert complete_device_id('*PPD-Adobe: "4.3"\n*DefaultDuplex: None\n') is None  # nothing to build it from
    assert '"MFG:Generic;MDL:Generic;"' in complete_device_id('*ModelName: "Generic"\n')  # one word: both
    multi = '*ModelName: "A B"\n*1284DeviceID: "CMD:PS;\nCLS:PRINTER;"\n'
    assert complete_device_id(multi) is None                                     # spread over lines


class _IdCups(Cups):
    def __init__(self, ppd, exists=True, ppd_file=""):
        super().__init__("/tmp/none.sock")
        self.ppd, self.exists, self.calls, self.written, self.ppd_file = ppd, exists, [], b"", ppd_file

    def get_ppd_bytes(self, name):
        return self.ppd

    def _exists(self, name):
        return self.exists

    def _run(self, args, timeout=30):
        self.calls.append(list(args))
        if "-P" in args and self.ppd_file:  # the new description exists while lpadmin runs
            assert args[args.index("-P") + 1] == self.ppd_file
            with open(self.ppd_file, "rb") as f:
                self.written = f.read()
        return ""


def test_complete_device_id_rewrites_the_description_byte_exact(tmp_path, monkeypatch):
    from app import cups as cups_mod
    ppd = GENERIC.encode() + b'*OpenUI *Option1/Fach f\xfcr Papier: PickOne\n'  # Latin-1, not UTF-8
    c = _IdCups(ppd, ppd_file=str(tmp_path / "new.ppd"))
    monkeypatch.setattr(cups_mod.tempfile, "mkstemp",
                        lambda **kw: (os.open(c.ppd_file, os.O_WRONLY | os.O_CREAT, 0o600), c.ppd_file))
    assert c.complete_device_id("seminar") is True
    assert c.calls == [["lpadmin", "-p", "seminar", "-P", c.ppd_file]]
    assert c.written == ppd.replace(b'"CMD:PS;"', b'"MFG:Generic;MDL:PostScript Printer;CMD:PS;"')
    assert not (tmp_path / "new.ppd").exists()                     # temporary copy removed
    for quiet in (_IdCups(None), _IdCups(c.written), _IdCups(ppd, exists=False)):
        assert quiet.complete_device_id("seminar") is False and quiet.calls == []


def test_new_queue_and_driver_change_complete_the_device_id(tmp_path, monkeypatch):
    from app import cups as cups_mod
    c = _IdCups(GENERIC.encode(), ppd_file=str(tmp_path / "new.ppd"))
    monkeypatch.setattr(cups_mod.tempfile, "mkstemp",
                        lambda **kw: (os.open(c.ppd_file, os.O_WRONLY | os.O_CREAT, 0o600), c.ppd_file))
    monkeypatch.setattr(c, "printers", lambda: [])
    monkeypatch.setattr(c, "apply_defaults", lambda name, d: [])
    c.add("seminar", "Seminarraum 2", "", "socket://192.0.2.50:9100", "postscript", True, {})
    assert [a[:4] for a in c.calls] == [["lpadmin", "-p", "seminar", "-v"], ["lpadmin", "-p", "seminar", "-P"]]
    c.calls.clear()
    c.change_driver("seminar", "raw", "", "socket://192.0.2.50:9100")
    assert c.calls == [["lpadmin", "-p", "seminar", "-m", "raw"]]  # raw: no description to complete

    def broken(args, timeout=30):
        if "-P" in args:
            raise CupsError("tool_failed")
        return ""
    c.calls.clear()
    monkeypatch.setattr(c, "_run", broken)
    c.change_driver("seminar", "postscript", "", "socket://192.0.2.50:9100")  # still succeeds
