"""Control of the local CUPS server.

Reading: IPP through the Unix socket (structured data).
Writing: the official tools lpadmin, cupsenable, cancel, lpmove ...
They are always called with an argument list, never through a shell.
"""

from __future__ import annotations

import functools
import http.client
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any

from . import ipp
from .i18n import AppError

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
# The display name also becomes the Windows printer name, hence no \ , ! or quotes
DISPLAY_RE = re.compile(r"^[\w(][\w .()+&-]{0,79}$")
TEXT_RE = re.compile(r"^[^\x00-\x1f\x7f]{0,120}$")
VALUE_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
# Driver (PPD) names as listed by "lpinfo -m": no spaces, no leading dash
PPD_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9:/._+%,=-]{0,254}$")

# The only programs Spool Center runs, resolved once. The program is always taken from here, never
# from the argument list, so no value from a request or the partner server can choose what runs.
TOOLS = {name: shutil.which(name) or name for name in
         ("lpadmin", "lpinfo", "lp", "lpmove", "cancel", "cupsenable", "cupsdisable", "cupsaccept",
          "cupsreject")}

DEFAULT_KEYS = ("sides", "print-color-mode", "media-source", "media")
DRIVERS = ("everywhere", "postscript", "raw", "model")
GENERIC_PS = "drv:///sample.drv/generic.ppd"

TESTPAGES = ["/usr/share/cups/data/testprint", "/usr/share/cups/data/default-testpage.pdf"]


class CupsError(AppError):
    pass


def _one_at_a_time(method: Any) -> Any:
    @functools.wraps(method)
    def run(self: Any, *args: Any, **kwargs: Any) -> Any:
        with self._queues_lock:
            return method(self, *args, **kwargs)
    return run


# IPP media names → names in PPD files (the way CUPS assigns them)
PWG_TO_PPD_SIZE = {
    "iso_a3_297x420mm": "A3", "iso_a4_210x297mm": "A4", "iso_a5_148x210mm": "A5",
    "iso_a6_105x148mm": "A6", "iso_b5_176x250mm": "ISOB5", "jis_b5_182x257mm": "B5",
    "na_letter_8.5x11in": "Letter", "na_legal_8.5x14in": "Legal",
    "na_executive_7.25x10.5in": "Executive", "na_ledger_11x17in": "Tabloid",
    "iso_dl_110x220mm": "EnvDL", "iso_c5_162x229mm": "EnvC5", "iso_c6_114x162mm": "EnvC6",
    "na_number-10_4.125x9.5in": "Env10", "na_index-4x6_4x6in": "4x6",
    "na_5x7_5x7in": "5x7", "oe_photo-l_3.5x5in": "3.5x5", "na_index-3x5_3x5in": "3x5",
}
SIDES_TO_PPD = {"one-sided": ["None"], "two-sided-long-edge": ["DuplexNoTumble"],
                "two-sided-short-edge": ["DuplexTumble"]}
COLOR_TO_PPD = {"monochrome": ["Gray", "FastGray", "DeviceGray", "Grayscale", "KGray", "CMYGray"],
                "color": ["RGB", "CMYK", "DeviceRGB", "Color"]}
_PPD_CHOICE_RE = re.compile(r"^\*(Duplex|ColorModel|InputSlot|PageSize)\s+([^/:\s]+)")


def ppdize(keyword: str) -> str:
    """media-source "by-pass-tray" → PPD name "ByPassTray" (the way CUPS does it)."""
    out, upper = [], True
    for ch in keyword:
        if ch in "-_.":
            upper = True
            continue
        out.append(ch.upper() if upper else ch)
        upper = False
    return "".join(out)


def ppd_choices(ppd_text: str) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    for line in ppd_text.splitlines():
        m = _PPD_CHOICE_RE.match(line)
        if m:
            result.setdefault(m.group(1), []).append(m.group(2))
    return result


def ppd_default_args(choices: dict[str, list[str]], defaults: dict[str, str]) -> tuple[list[str], list[str]]:
    """Translates IPP defaults into PPD options. Returns (arguments, skipped keys)."""
    args: list[str] = []
    skipped: list[str] = []

    def pick(key: str, candidates: list[str]) -> str | None:
        avail = {c.lower(): c for c in choices.get(key, [])}
        for cand in candidates:
            if cand.lower() in avail:
                return avail[cand.lower()]
        return None

    for ipp_key, value in defaults.items():
        if not value:
            continue
        if ipp_key == "sides":
            key, cands = "Duplex", SIDES_TO_PPD.get(value, [])
        elif ipp_key == "print-color-mode":
            key, cands = "ColorModel", COLOR_TO_PPD.get(value, [])
        elif ipp_key == "media-source":
            key, cands = "InputSlot", [ppdize(value)]
        elif ipp_key == "media":
            key, cands = "PageSize", [PWG_TO_PPD_SIZE[value]] if value in PWG_TO_PPD_SIZE else []
        else:
            continue
        choice = pick(key, cands)
        if choice:
            args += ["-o", f"{key}={choice}"]
            if ipp_key == "print-color-mode":
                # CUPS also keeps the color mode as a separate option
                args += ["-o", f"print-color-mode-default={value}"]
        else:
            skipped.append(ipp_key)
    return args, skipped


_MEDIA_SOURCES = (["auto", "main", "alternate", "manual", "by-pass-tray", "envelope", "large-capacity",
                   "photo", "top", "middle", "bottom", "side", "left", "right", "rear", "center",
                   "disc", "main-roll", "alternate-roll"]
                  + [f"tray-{i}" for i in range(1, 21)] + [f"roll-{i}" for i in range(1, 11)])
_PPD_DEFAULT_RE = re.compile(r"^\*Default(Duplex|ColorModel|InputSlot|PageSize):\s*(\S+)")


_DUPLEX_CONSTRAINT_RE = re.compile(r"^\*UIConstraints:\s*\*Duplex\s+\*(\w+)\s+(False|NotInstalled|None)\s*$",
                                   re.M)


def duplexer_args(ppd_text: str, args: list[str]) -> list[str]:
    """Two-sided as default needs the duplex unit marked as installed, if the driver has such an
    option (Generic PostScript: "Option1/Duplexer"). Otherwise CUPS keeps answering clients
    "one-sided" although the description says two-sided."""
    if not any(a.startswith("Duplex=") and not a.endswith("=None") for a in args):
        return []
    out: list[str] = []
    for opt, _off in dict.fromkeys(_DUPLEX_CONSTRAINT_RE.findall(ppd_text)):
        values = re.findall(rf"^\*{opt}\s+([^/:\s]+)", ppd_text, re.M)
        on = next((c for c in values if c.lower() in ("true", "installed")), None)
        if on:
            out += ["-o", f"{opt}={on}"]
    return out


def ppd_to_ipp(ppd_text: str) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Reads defaults and choices from a PPD and translates them into IPP names."""
    choices = ppd_choices(ppd_text)
    size_rev = {v.lower(): k for k, v in PWG_TO_PPD_SIZE.items()}
    src_rev = {ppdize(k).lower(): k for k in _MEDIA_SOURCES}
    gray = {c.lower() for c in COLOR_TO_PPD["monochrome"]}
    color = {c.lower() for c in COLOR_TO_PPD["color"]}

    def to_ipp(key: str, choice: str) -> str | None:
        c = choice.lower()
        if key == "Duplex":
            return {"none": "one-sided", "duplexnotumble": "two-sided-long-edge",
                    "duplextumble": "two-sided-short-edge"}.get(c)
        if key == "ColorModel":
            if c in gray:
                return "monochrome"
            if c in color:
                return "color"
            return None
        if key == "InputSlot":
            return src_rev.get(c)
        if key == "PageSize":
            return size_rev.get(c)
        return None

    ipp_key = {"Duplex": "sides", "ColorModel": "print-color-mode",
               "InputSlot": "media-source", "PageSize": "media"}
    avail: dict[str, list[str]] = {}
    for key, lst in choices.items():
        vals = []
        for ch in lst:
            v = to_ipp(key, ch)
            if v and v not in vals:
                vals.append(v)
        if vals:
            avail[ipp_key[key]] = vals
    defaults: dict[str, str] = {}
    for line in ppd_text.splitlines():
        m = _PPD_DEFAULT_RE.match(line)
        if m:
            v = to_ipp(m.group(1), m.group(2))
            if v:
                defaults[ipp_key[m.group(1)]] = v
    return defaults, avail


_PPD_STRING_RE = re.compile(r'^\*(1284DeviceID|Manufacturer|ModelName|NickName)\s*:\s*"([^"]*)"\s*$')


def _id_value(text: str) -> str:
    """A value for the device ID: no field separators, no control characters, short."""
    text = re.sub(r"[;:\"\x00-\x1f\x7f]", " ", text)
    return " ".join(text.split())[:64].strip()


def complete_device_id(ppd_text: str) -> str | None:
    """Adds manufacturer and model to the device ID of a printer description, if they are missing.

    CUPS reports the *1284DeviceID of the PPD as printer-device-id. Windows builds the hardware ID
    of an IPP printer from MFG and MDL; without them ("CMD:PS;" of the generic PostScript driver)
    setting up the printer fails with the misleading "The printer already exists". Returns the
    changed text, or None if nothing needs to change (or nothing sensible can be added).
    Existing fields stay as they are.
    """
    lines = ppd_text.splitlines(keepends=True)
    found: dict[str, tuple[int, str]] = {}
    for i, line in enumerate(lines):
        m = _PPD_STRING_RE.match(line.rstrip("\r\n"))
        if m and m.group(1) not in found:
            found[m.group(1)] = (i, m.group(2))
    if any(ln.startswith("*1284DeviceID") for ln in lines) and "1284DeviceID" not in found:
        return None  # spread over several lines or unusual: leave it alone
    fields: list[tuple[str, str]] = []
    for part in found.get("1284DeviceID", (0, ""))[1].split(";"):
        key, sep, value = part.partition(":")
        if sep and key.strip():
            fields.append((key.strip(), value.strip()))
    known = {k.upper(): v for k, v in fields if v}
    mfg = known.get("MFG") or known.get("MANUFACTURER")
    mdl = known.get("MDL") or known.get("MODEL")
    if mfg and mdl:
        return None
    model = _id_value(found.get("ModelName", (0, ""))[1] or found.get("NickName", (0, ""))[1])
    maker = _id_value(found.get("Manufacturer", (0, ""))[1])
    if not maker and model:
        maker = model.split(" ", 1)[0]
    if model and maker and model.lower().startswith(maker.lower() + " "):
        model = model[len(maker) + 1:].strip()
    mfg, mdl = mfg or maker, mdl or model
    if not mfg or not mdl:
        return None
    rest = [(k, v) for k, v in fields if k.upper() not in ("MFG", "MANUFACTURER", "MDL", "MODEL")]
    value = "".join(f"{k}:{v};" for k, v in [("MFG", mfg), ("MDL", mdl), *rest])
    eol = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
    new_line = f'*1284DeviceID: "{value}"{eol}'
    if "1284DeviceID" in found:
        lines[found["1284DeviceID"][0]] = new_line
    else:
        anchor = found.get("ModelName") or found.get("NickName")
        if anchor is None:
            return None
        lines.insert(anchor[0] + 1, new_line)
    return "".join(lines)


def parse_lpinfo(output: str) -> list[tuple[str, str]]:
    """'drv:///hpcups.drv/hp-laserjet_1320.ppd HP LaserJet 1320 Series, hpcups 3.x' → (name, description)."""
    result = []
    for line in output.splitlines():
        name, _, desc = line.strip().partition(" ")
        if not name or name in ("everywhere", "raw") or not PPD_NAME_RE.match(name):
            continue
        result.append((name, desc.strip() or name))
    return result


def _driver_rank(desc: str) -> int:
    d = desc.lower()
    if "hpcups" in d:
        return 0  # HP's own driver, usually the best choice for HP printers
    if "recommended" in d:
        return 1
    if "postscript" in d:
        return 2
    return 3


def search_drivers(drivers: list[tuple[str, str]], query: str, limit: int = 40) -> list[dict[str, str]]:
    tokens = [t for t in re.split(r"[\s,;]+", query.lower()) if t][:8]
    if not tokens:
        return []
    hits = []
    for name, desc in drivers:
        hay = f"{desc} {name}".lower()
        if all(t in hay for t in tokens):
            # whole-word matches first: "1320" should rank "1320 Series" above "1320n"
            whole = sum(1 for t in tokens if re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])", hay))
            hits.append((_driver_rank(desc), -whole, len(desc), desc, name))
    hits.sort()
    return [{"ppd": name, "name": desc} for *_, desc, name in hits[:limit]]


def _plain_model(text: str) -> str:
    """ "hp LaserJet 1320 series" and "HP LaserJet 1320 Series" are the same model, "1320n" is another one."""
    text = re.sub(r"\bhewlett[- ]packard\b", "hp", text.lower())
    words = re.sub(r"[^a-z0-9+]+", " ", text).split()
    words = [w for i, w in enumerate(words) if w not in ("series", "printer") and (i == 0 or w != words[i - 1])]
    return " ".join(words)


def driver_for(drivers: list[tuple[str, str]], model: str) -> tuple[str, str] | None:
    """The installed driver (ppd, name) made for exactly this model; None rather than a similar one.
    Drivers that need a separately installed part ("requires proprietary plugin") would print nothing."""
    wanted = _plain_model(model)
    if len(wanted.split()) < 2:             # only a manufacturer, or nothing
        return None
    hits = []
    for name, desc in drivers:
        if "proprietary plugin" in desc.lower() or name.startswith("driverless"):
            continue
        made = _plain_model(re.split(r",| Foomatic/| - CUPS\+| \(recommended\)", desc, maxsplit=1)[0])
        variant = re.sub(r" (pcl3|ps|postscript|pdf)$", "", made)
        if wanted in (made, variant):
            hits.append((made != wanted, _driver_rank(desc), len(desc), desc, name))
    if not hits:
        return None
    *_, desc, name = min(hits)
    return name, desc


class Cups:
    def __init__(self, socket_path: str):
        self.socket = socket_path
        self.env = {**os.environ, "CUPS_SERVER": socket_path, "LC_ALL": "C.UTF-8", "LANG": "C.UTF-8"}
        self._drivers: list[tuple[str, str]] = []
        self._drivers_at = 0.0
        self._drivers_lock = threading.Lock()
        # Creating, renaming, changing and deleting queues one at a time: "does it exist?" and the
        # change must not interleave (two requests creating the same name, the web interface and the
        # redundancy sync at the same moment)
        self._queues_lock = threading.RLock()

    # --- helpers ---
    def _run(self, args: list[str], timeout: int = 30) -> str:
        tool = args[0]
        program = TOOLS.get(tool)
        if program is None:
            raise CupsError("tool_missing", tool=tool)
        try:
            # executable= decides what runs; args only supplies argv (no shell)
            res = subprocess.run(args, executable=program, env=self.env, capture_output=True, text=True,
                                 timeout=timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            raise CupsError("tool_timeout", tool=tool) from exc
        except FileNotFoundError as exc:
            raise CupsError("tool_missing", tool=tool) from exc
        if res.returncode != 0:
            text = (res.stderr or res.stdout or "").strip()
            if "Unable to create PPD" in text or "does not support required IPP attributes" in text:
                raise CupsError("ppd_failed")
            if any(s in text for s in ("Unable to connect", "Connection refused", "No route to host",
                                       "Host is down")):
                raise CupsError("printer_unreachable")
            # Drop deprecation notes, keep the real error lines
            lines = [ln for ln in text.splitlines() if "deprecated" not in ln.lower()]
            msg = " ".join(ln.split(": ", 1)[-1] for ln in lines[-3:])[:300]
            if msg:
                raise CupsError("tool_failed", raw=msg)
            raise CupsError("tool_failed", tool=tool)
        return res.stdout

    def _request(self, resource: str, op: int, attrs: list, timeout: float = 10.0) -> ipp.IppResponse:
        try:
            resp = ipp.local_request(self.socket, resource, op, attrs, timeout=timeout)
        except ipp.IppError as exc:
            raise CupsError("cups_unreachable", status=503, detail=str(exc)) from exc
        if not resp.ok and resp.status != 0x0406:  # not-found = empty list
            msg = str(resp.first(ipp.TAG_OPERATION).get("status-message", "") or "").strip()
            # (not "status=": that is the HTTP status of the answer)
            if msg:
                raise CupsError("cups_error", detail=msg)
            raise CupsError("cups_error_code", code=f"0x{resp.status:04x}")
        return resp

    def alive(self) -> bool:
        try:
            self._request("/", ipp.CUPS_GET_PRINTERS,
                          ipp.std_operation_attrs("ipp://localhost/") +
                          [(ipp.TAG_KEYWORD, "requested-attributes", ["printer-name"])], timeout=3)
            return True
        except CupsError:
            return False

    # --- reading ---
    def printers(self) -> list[dict[str, Any]]:
        attrs = ipp.std_operation_attrs("ipp://localhost/")
        attrs.append((ipp.TAG_KEYWORD, "requested-attributes", [
            "printer-name", "printer-info", "printer-location", "device-uri",
            "printer-make-and-model", "printer-state", "printer-state-reasons",
            "printer-state-message", "printer-is-shared", "printer-is-accepting-jobs",
            "queued-job-count", "printer-type",
        ]))
        resp = self._request("/", ipp.CUPS_GET_PRINTERS, attrs)
        out = []
        for pa in resp.all(ipp.TAG_PRINTER):
            name = pa.get("printer-name")
            if not isinstance(name, str):
                continue
            ptype = pa.get("printer-type") or 0
            reasons = [r for r in ipp.as_list(pa.get("printer-state-reasons"))
                       if isinstance(r, str) and r != "none"]
            out.append({
                "name": name,
                "display": str(pa.get("printer-info") or name),
                "location": str(pa.get("printer-location") or ""),
                "device_uri": str(pa.get("device-uri") or ""),
                "model": str(pa.get("printer-make-and-model") or ""),
                "state": {3: "idle", 4: "processing", 5: "stopped"}.get(pa.get("printer-state"), "unknown"),
                "reasons": reasons,
                "message": str(pa.get("printer-state-message") or ""),
                "shared": bool(pa.get("printer-is-shared")),
                "accepting": bool(pa.get("printer-is-accepting-jobs")),
                "queued": int(pa.get("queued-job-count") or 0),
                "is_class": bool(ptype & 0x0001) if isinstance(ptype, int) else False,
            })
        out.sort(key=lambda p: p["display"].lower())
        return out

    def jobs(self, which: str = "not-completed", limit: int = 500) -> list[dict[str, Any]]:
        attrs = ipp.std_operation_attrs("ipp://localhost/")
        attrs += [
            (ipp.TAG_KEYWORD, "which-jobs", which),
            (ipp.TAG_BOOLEAN, "my-jobs", False),
            (ipp.TAG_INTEGER, "limit", limit),
            (ipp.TAG_KEYWORD, "requested-attributes", [
                "job-id", "job-name", "job-originating-user-name", "job-printer-uri",
                "job-state", "job-state-reasons", "time-at-creation", "time-at-completed",
                "job-k-octets", "job-impressions-completed", "job-media-sheets-completed",
                "job-originating-host-name", "job-printer-state-message",
            ]),
        ]
        resp = self._request("/", ipp.OP_GET_JOBS, attrs)
        out = []
        for ja in resp.all(ipp.TAG_JOB):
            jid = ja.get("job-id")
            if not isinstance(jid, int):
                continue
            puri = str(ja.get("job-printer-uri") or "")
            out.append({
                "id": jid,
                "title": str(ja.get("job-name") or ""),
                "user": str(ja.get("job-originating-user-name") or ""),
                "host": str(ja.get("job-originating-host-name") or ""),
                "printer": puri.rsplit("/", 1)[-1] if puri else "",
                "state": {3: "pending", 4: "held", 5: "processing", 6: "stopped",
                          7: "canceled", 8: "aborted", 9: "completed"}.get(ja.get("job-state"), "unknown"),
                "reasons": [r for r in ipp.as_list(ja.get("job-state-reasons"))
                            if isinstance(r, str) and r != "none"][:5],
                "created": ja.get("time-at-creation") if isinstance(ja.get("time-at-creation"), int) else 0,
                "completed": ja.get("time-at-completed") if isinstance(ja.get("time-at-completed"), int) else 0,
                "kbytes": int(ja.get("job-k-octets") or 0),
                "pages": int(ja.get("job-impressions-completed") or 0),
                "sheets": int(ja.get("job-media-sheets-completed") or 0),
                "message": str(ja.get("job-printer-state-message") or "")[:200],
            })
        out.sort(key=lambda j: j["id"], reverse=True)
        return out

    # --- drivers by model ---
    def drivers(self) -> list[tuple[str, str]]:
        """All installed drivers (lpinfo -m), cached for 10 minutes."""
        with self._drivers_lock:
            if self._drivers and time.monotonic() - self._drivers_at < 600:
                return self._drivers
            self._drivers = parse_lpinfo(self._run(["lpinfo", "-m"], timeout=120))
            self._drivers_at = time.monotonic()
            return self._drivers

    def drivers_cached(self) -> list[tuple[str, str]]:
        """The drivers from the last "lpinfo -m" (possibly empty) – never runs it (for page views)."""
        return self._drivers

    def driver_name(self, ppd: str) -> str | None:
        for name, desc in self.drivers():
            if name == ppd:
                return desc
        return None

    def _model_arg(self, driver: str, ppd: str, uri: str) -> str:
        if driver not in DRIVERS:
            raise CupsError("driver_unknown")
        if driver == "everywhere":
            if not uri.startswith(("ipp://", "ipps://")):
                raise CupsError("everywhere_needs_ipp")
            return "everywhere"
        if driver == "postscript":
            return GENERIC_PS
        if driver == "raw":
            return "raw"
        # "driverless:ADDRESS" = the description is made from the printer's own answer (cups-filters); less strict
        # than "everywhere". Always the queue's own address: the one in the name may be a Bonjour name that this
        # server does not see, and nothing else may be asked.
        if (ppd or "").startswith("driverless:") and uri.startswith(("ipp://", "ipps://")):
            return "driverless:" + uri
        # Only drivers that are actually installed, so nothing arbitrary reaches lpadmin
        if not PPD_NAME_RE.match(ppd or "") or self.driver_name(ppd) is None:
            raise CupsError("driver_not_found")
        return ppd

    # --- writing ---
    @staticmethod
    def validate(name: str, display: str, location: str) -> None:
        if not NAME_RE.match(name or ""):
            raise CupsError("queue_name_invalid")
        if not DISPLAY_RE.match(display or ""):
            raise CupsError("display_invalid")
        if not TEXT_RE.match(location or ""):
            raise CupsError("location_invalid")

    @_one_at_a_time
    def add(self, name: str, display: str, location: str, uri: str, driver: str,
            shared: bool, defaults: dict[str, str], ppd: str = "") -> list[str]:
        """Creates the queue. Returns the defaults that could not be applied."""
        self.validate(name, display, location)
        self.check_defaults(defaults)  # before lpadmin: a bad value must not leave a queue behind
        model = self._model_arg(driver, ppd, uri)
        if any(p["name"].lower() == name.lower() for p in self.printers()):
            raise CupsError("queue_exists")
        # lpadmin processes its arguments in order: -E (enable) must come last,
        # otherwise a half-created queue exists before the driver is chosen.
        args = ["lpadmin", "-p", name, "-v", uri, "-m", model,
                "-D", display, "-L", location,
                "-o", f"printer-is-shared={'true' if shared else 'false'}",
                "-o", "printer-error-policy=retry-job", "-E"]
        # "everywhere" queries the printer and builds the description from it
        try:
            self._run(args, timeout=90)
            if driver == "raw":
                return []
            self._complete_device_id_quietly(name)
            return self.apply_defaults(name, defaults)
        except Exception:
            # remove a half-created queue again (also when setting the defaults failed)
            if any(p["name"] == name for p in self.printers()):
                try:
                    self._run(["lpadmin", "-x", name])
                except CupsError:
                    pass
            raise

    @staticmethod
    def check_defaults(defaults: dict[str, str] | None) -> None:
        for k, v in (defaults or {}).items():
            if k in DEFAULT_KEYS and v and not VALUE_RE.match(v):
                raise CupsError("value_invalid", field=k)

    def _complete_device_id_quietly(self, name: str) -> None:
        # The queue works without it: a failure here must not fail creating it
        try:
            self.complete_device_id(name)
        except CupsError:
            pass

    def modify(self, name: str, display: str, location: str, shared: bool,
               defaults: dict[str, str]) -> list[str]:
        self.validate(name, display, location)
        self._run(["lpadmin", "-p", name, "-D", display, "-L", location,
                   "-o", f"printer-is-shared={'true' if shared else 'false'}"])
        return self.apply_defaults(name, defaults)

    @_one_at_a_time
    def rename(self, old: str, new: str) -> None:
        """Gives a queue a new name. CUPS cannot rename queues: a new queue is created with the same
        address, printer description (including its defaults), name, location and sharing; waiting
        jobs move over, paused / not accepting carries over, then the old queue is removed."""
        self._check_name(old)
        self._check_name(new)
        if new == old:
            return
        if new.lower() == old.lower():
            # CUPS compares names without case: take a detour over a free name
            detour = next(f"{new[:50]}-renaming{i or ''}" for i in range(100)
                          if not self._exists(f"{new[:50]}-renaming{i or ''}"))
            self.rename(old, detour)
            self.rename(detour, new)
            return
        if self._exists(new):
            raise CupsError("queue_exists")
        cur = next((p for p in self.printers() if p["name"] == old), None)
        if cur is None:
            raise CupsError("not_found", status=404)
        ppd = self.get_ppd_bytes(old)
        tmp = ""
        try:
            if ppd:
                fd, tmp = tempfile.mkstemp(prefix="sc-rename-", suffix=".ppd")
                with os.fdopen(fd, "wb") as f:
                    f.write(ppd)
                model = ["-P", tmp]
            else:
                model = ["-m", "raw"]
            self.validate(new, cur["display"], cur["location"])
            args = ["lpadmin", "-p", new, "-v", cur["device_uri"], *model,
                    "-D", cur["display"], "-L", cur["location"],
                    "-o", f"printer-is-shared={'true' if cur['shared'] else 'false'}",
                    "-o", "printer-error-policy=retry-job", "-E"]
            try:
                self._run(args, timeout=90)
            except CupsError:
                if self._exists(new):
                    try:
                        self._run(["lpadmin", "-x", new])
                    except CupsError:
                        pass
                raise
        finally:
            if tmp:
                os.remove(tmp)
        if not cur["accepting"]:
            self._run(["cupsreject", new])
        # The old queue takes no new jobs from now on; then all its jobs move – also those that came
        # in while the new queue was being created – so deleting it loses none
        self._run(["cupsreject", old])
        try:
            self._run(["lpmove", old, new])
        except CupsError:
            if cur["accepting"]:   # the old queue keeps working as before
                try:
                    self._run(["cupsaccept", old])
                except CupsError:
                    pass
            raise
        if cur["state"] == "stopped":
            self._run(["cupsdisable", new])
        self._run(["lpadmin", "-x", old])

    def _exists(self, name: str) -> bool:
        return any(p["name"].lower() == name.lower() for p in self.printers())

    @_one_at_a_time
    def change_driver(self, name: str, driver: str, ppd: str, uri: str) -> None:
        """Switches the driver of an existing queue (device address stays)."""
        self._check_name(name)
        model = self._model_arg(driver, ppd, uri)
        self._run(["lpadmin", "-p", name, "-m", model], timeout=90)
        if driver != "raw":
            self._complete_device_id_quietly(name)

    def get_ppd(self, name: str) -> str | None:
        data = self.get_ppd_bytes(name)
        return data.decode("utf-8", "replace") if data is not None else None

    def get_ppd_bytes(self, name: str) -> bytes | None:
        """The printer description exactly as stored (PPD files are often not UTF-8)."""
        self._check_name(name)
        conn = ipp._UnixHTTPConnection(self.socket, 10)
        try:
            conn.request("GET", f"/printers/{name}.ppd", headers={"Host": "localhost"})
            resp = conn.getresponse()
            data = resp.read(4 * 1024 * 1024)
            return data if resp.status == 200 else None
        except (OSError, http.client.HTTPException) as exc:
            raise CupsError("cups_unreachable", status=503, detail=str(exc)) from exc
        finally:
            conn.close()

    def _set_ppd(self, name: str, data: bytes) -> None:
        fd, tmp = tempfile.mkstemp(prefix="sc-ppd-", suffix=".ppd")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            self._run(["lpadmin", "-p", name, "-P", tmp], timeout=60)
        finally:
            os.remove(tmp)

    def complete_device_id(self, name: str) -> bool:
        """Adds a missing manufacturer / model to the device ID of the queue (see complete_device_id).
        Returns True if the printer description was changed."""
        data = self.get_ppd_bytes(name)
        if data is None:
            return False  # raw queue: no description
        # latin-1 maps every byte to one character and back: the rest of the file stays byte-identical
        new = complete_device_id(data.decode("latin-1"))
        if new is None:
            return False
        if not self._exists(name):
            return False  # removed meanwhile: "lpadmin -p … -P" would create it again
        self._set_ppd(name, new.encode("latin-1"))
        return True

    def options(self, name: str) -> dict[str, Any]:
        """Current defaults and possible values of a queue."""
        ppd = self.get_ppd(name)
        if not ppd:
            return {"defaults": {}, "choices": {}}
        defaults, choices = ppd_to_ipp(ppd)
        return {"defaults": defaults, "choices": choices}

    def apply_defaults(self, name: str, defaults: dict[str, str]) -> list[str]:
        """Sets defaults (duplex, color, tray, paper) in the printer description.

        CUPS 2.x reports the defaults from the PPD file to clients, so they are
        set there and not just stored as a loose option.
        """
        self.check_defaults(defaults)
        wanted = {k: v for k, v in (defaults or {}).items() if k in DEFAULT_KEYS and v}
        if not wanted:
            return []
        ppd = self.get_ppd(name)
        if not ppd:
            return sorted(wanted)  # raw queue: no description, no defaults
        args, skipped = ppd_default_args(ppd_choices(ppd), wanted)
        args += duplexer_args(ppd, args)
        if args:
            self._run(["lpadmin", "-p", name, *args])
        return skipped

    def set_device(self, name: str, uri: str) -> None:
        """New device address (uri built from checked parts by the caller)."""
        self._check_name(name)
        self._run(["lpadmin", "-p", name, "-v", uri])

    def set_shared(self, name: str, shared: bool) -> None:
        self._check_name(name)
        self._run(["lpadmin", "-p", name, "-o", f"printer-is-shared={'true' if shared else 'false'}"])

    @_one_at_a_time
    def delete(self, name: str) -> None:
        self._check_name(name)
        self._run(["lpadmin", "-x", name])

    def action(self, name: str, action: str) -> None:
        self._check_name(name)
        # Each command spelled out: the program is always a fixed name, only the queue is variable
        if action == "pause":
            self._run(["cupsdisable", name])
        elif action == "resume":
            self._run(["cupsenable", name])
        elif action == "reject":
            self._run(["cupsreject", name])
        elif action == "accept":
            self._run(["cupsaccept", name])
        elif action == "cancel-all":
            self._run(["cancel", "-a", name])
        else:
            raise CupsError("action_unknown")

    def test_page(self, name: str) -> str:
        """Sends a test page and returns the job id (e.g. "PRINTER2-3")."""
        self._check_name(name)
        for path in TESTPAGES:
            if os.path.exists(path):
                out = self._run(["lp", "-d", name, "-t", "Spool Center test page", "--", path])
                m = re.search(r"request id is (\S+)", out)
                return m.group(1) if m else ""
        raise CupsError("no_testpage")

    def move_jobs(self, source: str, target: str) -> None:
        self._check_name(source)
        self._check_name(target)
        if source == target:
            raise CupsError("same_queue")
        self._run(["lpmove", source, target])

    def job_action(self, job_id: int, action: str, target: str = "") -> None:
        if not isinstance(job_id, int) or job_id <= 0:
            raise CupsError("job_invalid")
        if action == "cancel":
            self._run(["cancel", str(job_id)])
        elif action == "hold":
            self._run(["lp", "-i", str(job_id), "-H", "hold"])
        elif action == "release":
            self._run(["lp", "-i", str(job_id), "-H", "resume"])
        elif action == "move":
            self._check_name(target)
            self._run(["lpmove", str(job_id), target])
        else:
            raise CupsError("action_unknown")

    @staticmethod
    def _check_name(name: str) -> None:
        if not NAME_RE.match(name or ""):
            raise CupsError("queue_name_invalid")
