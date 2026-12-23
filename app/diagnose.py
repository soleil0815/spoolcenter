"""Diagnostic package: an anonymized ZIP to pass on when something does not work.

    Settings → Backup and diagnostics → Download diagnostic package     (web interface)
    docker exec spoolcenter spoolcenter-diagnose               (findings as text)
    docker exec spoolcenter spoolcenter-diagnose --zip > spoolcenter-diagnose.zip

Contents: README.txt, summary.txt (findings and the most important facts), diagnose.json (everything
structured) and log.txt (the newest lines of the program log and of the container start).

What makes it anonymous
* IP addresses, host and domain names, e-mail addresses, AD paths (CN=…,DC=…), DOMAIN\\user and
  every word of a known identifying value (user names, AD settings, server name, certificate names)
  are replaced by stable pseudonyms such as ``ip-2 (private)`` or ``host-1``: the same value gets the
  same pseudonym everywhere in one package, so connections stay visible.
* Kept on purpose, because they are needed to find printer problems: queue and display names of the
  printers, printer models and drivers, printer UUIDs (they show up in Windows device IDs).
* Never in the package: passwords, keys, the pairing code, the setup code, document names, user
  names of print jobs, printer locations, the AD groups of printers (only their number), the
  certificate fingerprint.

Keeping it complete – enforced by tests/test_diagnose.py: every environment variable the program
reads (app, start script, .env.example) and every stored setting must be classified below.
"""

from __future__ import annotations

import io
import ipaddress
import json
import os
import platform
import re
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timezone
from typing import Any, Callable

FORMAT = 1                 # structure of diagnose.json – raise on incompatible changes
_LOG_USER = re.compile(r" spoolcenter: (?:Login (\S+) \(|Password changed for (\S+)$|Setup completed, admin (\S+)$)")
_OLD_FAILED = re.compile(r"Failed login for .* from")
# Start log: the names CUPS uses for the own certificate (host names, also short ones like "ps")
_CERT_NAMES = re.compile(r"(own certificate used for )(.+)$")
LOG_LINES = 3000           # newest lines of the program log in log.txt
LOG_DIR = "log"            # below the app data folder (applog.py)
START_LOG = os.environ.get("SPOOLCENTER_START_LOG", "/run/spoolcenter/start.log")
HEALTH_SCRIPT = "/opt/spoolcenter/docker/cluster-check.sh"
SLOW_MS = 2000             # a health answer slower than this risks "unhealthy" (Python timeout: 3 s)

# --- classification of environment variables and settings -------------------------------------

ENV_SHOW = {
    "WEB_PORT", "CUPS_PORT", "WEB_HTTPS", "BONJOUR", "JOB_HISTORY", "CUPS_LOGLEVEL", "POLL_INTERVAL",
    "TRUST_PROXY", "SESSION_IDLE_HOURS", "PAPER_SIZE", "LDAP_TLS_VERIFY", "LDAP_STARTTLS", "LDAP_KERBEROS",
    "SPOOLCENTER_VERSION", "TZ", "CLUSTER_SYNC_INTERVAL", "APP_USER", "SPOOLCENTER_DATA",
    "SPOOLCENTER_DATA_ROOT", "CUPS_SOCKET", "SPOOLCENTER_RUN", "CLUSTER_STATE_FILE", "CLUSTER_CAPS_FILE",
    "APP_DIR", "TEMPLATES", "AVAHI_CONF", "SPOOLCENTER_START_LOG", "LANG",
    "CONFIG_FILE", "SPOOLCENTER_CONFIG", "SPOOLCENTER_BACKUP",
}
ENV_ANON = {"ALLOW_FROM", "LDAP_URL", "LDAP_DOMAIN", "LDAP_BASE_DN", "LDAP_ADMIN_GROUP", "LDAP_CA_FILE",
            "SOURCE_URL", "LDAP_BIND_USER"}
ENV_MASK = {"CLUSTER_PEER", "CLUSTER_KEY", "CLUSTER_VIP", "LDAP_BIND_PASSWORD"}   # only whether they are set
SETTINGS_SHOW = {"hide_job_names", "encrypted_only", "auto_backup"}
SETTINGS_ANON = {"public_host"}
SETTINGS_COUNT = {"group_ous"}   # only how many

LEVELS = ("error", "warn", "info")

# --- texts (summary, web interface) -------------------------------------------------------------

TEXTS: dict[str, tuple[str, str]] = {
    "health_failed": ("The container health check fails: {detail}",
                      "Der Gesundheitscheck des Containers schlägt fehl: {detail}"),
    "health_slow": ("The web interface answered the health check only after {ms} ms – Docker may "
                    "report the container as unhealthy.",
                    "Die Weboberfläche hat den Gesundheitscheck erst nach {ms} ms beantwortet – Docker "
                    "meldet den Container dann womöglich als ungesund."),
    "cups_down": ("CUPS does not answer.", "CUPS antwortet nicht."),
    "cups_slow": ("CUPS needed {ms} ms to answer.", "CUPS hat {ms} ms für die Antwort gebraucht."),
    "process_missing": ("Not running: {name}.", "Läuft nicht: {name}."),
    "device_id": ("{printer}: the device ID lacks manufacturer or model – Windows cannot set the printer "
                  "up (\"The printer already exists\"). Read the printer again.",
                  "{printer}: Der Gerätekennung fehlen Hersteller oder Modell – Windows kann den Drucker "
                  "nicht einrichten („Der angegebene Drucker ist bereits vorhanden“). Drucker neu einlesen."),
    "only_self_signed": ("Only encrypted printing is on, but the server has no own certificate: Windows computers do "
                         "not trust it and cannot print (Settings → HTTPS certificate).",
                         "Nur verschlüsselt drucken ist eingeschaltet, aber der Server hat kein eigenes Zertifikat: "
                         "Windows-Rechner vertrauen ihm nicht und können nicht drucken (Einstellungen → "
                         "HTTPS-Zertifikat)."),
    "auto_backup": ("The automatic backup does not work: {error}", "Die automatische Sicherung klappt nicht: {error}"),
    "config_file": ("Configuration file: {error}", "Konfigurationsdatei: {error}"),
    "raw_queue": ("{printer}: without driver (raw) – no printer description, so no defaults; Windows "
                  "clients may not be able to set it up.",
                  "{printer}: ohne Treiber (raw) – keine Druckerbeschreibung, daher keine Standardwerte; "
                  "Windows-Rechner können ihn womöglich nicht einrichten."),
    "generic_ps": ("{printer}: generic PostScript – no duplex unit and no trays. A driver by model "
                   "offers them.",
                   "{printer}: allgemeines PostScript – keine Duplexeinheit und keine Fächer. Ein Treiber "
                   "nach Modell bietet sie."),
    "printer_stopped": ("{printer}: paused.", "{printer}: angehalten."),
    "printer_rejecting": ("{printer}: accepts no jobs.", "{printer}: nimmt keine Aufträge an."),
    "printer_reasons": ("{printer}: the printer reports {reasons}.", "{printer}: Der Drucker meldet {reasons}."),
    "jobs_waiting": ("{n} job(s) have been waiting for more than an hour.",
                     "{n} Auftrag/Aufträge warten seit über einer Stunde."),
    "jobs_failed": ("{n} job(s) failed in the last 7 days ({printers}).",
                    "{n} Auftrag/Aufträge sind in den letzten 7 Tagen fehlgeschlagen ({printers})."),
    "https_off": ("HTTPS is switched off (WEB_HTTPS=false).", "HTTPS ist ausgeschaltet (WEB_HTTPS=false)."),
    "tls_expired": ("The HTTPS certificate has expired.", "Das HTTPS-Zertifikat ist abgelaufen."),
    "tls_expiring": ("The own HTTPS certificate expires in {days} day(s).",
                     "Das eigene HTTPS-Zertifikat läuft in {days} Tag(en) ab."),
    "tls_missing": ("No HTTPS certificate could be read.", "Es ließ sich kein HTTPS-Zertifikat lesen."),
    "cluster_state": ("Redundancy: this server is in state {state} {detail}.",
                      "Redundanz: Dieser Server ist im Zustand {state} {detail}."),
    "cluster_nocap": ("Redundancy is set up, but the container lacks NET_ADMIN (cap_add in "
                      "docker-compose.yml).",
                      "Redundanz ist eingerichtet, aber dem Container fehlt NET_ADMIN (cap_add in der "
                      "docker-compose.yml)."),
    "cluster_peer": ("Redundancy: the partner server cannot be reached.",
                     "Redundanz: Der Partnerserver ist nicht erreichbar."),
    "cluster_versions": ("Redundancy: different versions – here {own}, partner {peer}.",
                         "Redundanz: unterschiedliche Versionen – hier {own}, Partner {peer}."),
    "cluster_sync": ("Redundancy: last synchronization failed: {error}",
                     "Redundanz: Der letzte Abgleich ist fehlgeschlagen: {error}"),
    "cluster_waiting": ("Redundancy: master without a paired standby server.",
                        "Redundanz: Master ohne gekoppelten Standby-Server."),
    "old_env": ("CLUSTER_PEER/CLUSTER_KEY/CLUSTER_VIP are still in .env – they are no longer used.",
                "CLUSTER_PEER/CLUSTER_KEY/CLUSTER_VIP stehen noch in der .env – sie werden nicht mehr "
                "verwendet."),
    "disk_low": ("Only {free} free in the data folder ({percent} %).",
                 "Im Datenordner sind nur noch {free} frei ({percent} %)."),
    "log_errors": ("{n} error(s) in the log in the last 24 hours.",
                   "{n} Fehler im Protokoll in den letzten 24 Stunden."),
    "db_broken": ("The database check failed: {detail}", "Die Prüfung der Datenbank ist fehlgeschlagen: {detail}"),
    "template_missing": ("Template {template} contains printers that no longer exist: {printers}.",
                         "Vorlage {template} enthält Drucker, die es nicht mehr gibt: {printers}."),
    "setup_open": ("No administrator set up yet (setup code in the container log).",
                   "Noch kein Administrator eingerichtet (Einrichtungscode im Containerprotokoll)."),
    "all_ok": ("No problems found.", "Keine Probleme gefunden."),
    "section_failed": ("Could not be read: {section} ({detail}).", "Ließ sich nicht lesen: {section} ({detail})."),
}
LEVEL_NAMES = {"error": ("ERROR", "FEHLER"), "warn": ("WARNING", "WARNUNG"), "info": ("NOTE", "HINWEIS")}


def text(code: str, lang: str, **params: Any) -> str:
    en, de = TEXTS.get(code, (code, code))
    try:
        return (de if lang == "de" else en).format(**params)
    except (KeyError, IndexError, ValueError):
        return de if lang == "de" else en


# --- anonymization ----------------------------------------------------------------------------------

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_URL = re.compile(r"\b([a-z][a-z0-9+.-]{1,15}://)([^/\s@]+@)?(\[[0-9A-Fa-f:.]+\]|[^/\s:?#\"'<>\[\]]+)")
_DN_PART = re.compile(r"\b(CN|OU|DC|O|L|ST|STREET|postalCode)=([^,;\"\n]+)", re.I)   # C= (country) stays
_DOMAIN_USER = re.compile(r"(?<![\w\\])([A-Za-z][\w-]{1,30})\\([\w.$-]{1,64})(?![\w\\])")
_IPV4 = re.compile(r"(?<![\w.])((?:\d{1,3}\.){3}\d{1,3})(/\d{1,2})?(?![\w.])")
_IPV6 = re.compile(r"(?<![\w:.])((?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4})(/\d{1,3})?(?![\w:])")
_FQDN = re.compile(r"(?<![\w.-])((?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+"
                   r"[A-Za-z][A-Za-z0-9-]{0,61}[A-Za-z0-9])(?![\w-])")
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_LONG_TOKEN = re.compile(r"(?<![\w-])[A-Za-z0-9_+/=-]{40,}(?![\w-])")   # keys, tokens (with digits)
_SETUP_CODE = re.compile(r"\b[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}\b")
_PAIRING = re.compile(r"\bSPC1-[A-Za-z0-9_=-]+")
_WORD = re.compile(r"[\w$-]+")
# Dotted names that are files, Python modules or our own: not host names
_FILE_ENDINGS = {
    "ppd", "drv", "py", "pyc", "conf", "log", "db", "sock", "pem", "crt", "cer", "key", "der", "pfx", "p12",
    "json", "txt", "sh", "html", "js", "css", "md", "pdf", "gz", "zip", "tar", "so", "service", "types",
    "convs", "test", "cgi", "png", "jpg", "jpeg", "svg", "ico", "woff2", "ini", "yml", "yaml", "env", "csv",
    "xml", "o", "tmp", "state", "ready", "fifo", "pid", "sqlite", "wal", "shm", "in", "out", "exe", "ps1",
}
_MODULE_HEADS = {
    "app", "uvicorn", "starlette", "fastapi", "asyncio", "spoolcenter", "python", "ldap3", "urllib3", "http",
    "email", "logging", "concurrent", "sqlite3", "ssl", "os", "sys", "socket", "subprocess", "threading",
    "pydantic", "anyio", "h11", "json", "collections", "importlib", "typing", "contextlib", "uvloop",
    "httptools", "sample", "cupsfilters", "hpcups", "hplip", "foomatic", "gutenprint", "lsb", "everywhere",
    "ipp", "ipps", "org", "freedesktop", "dbus", "avahi", "keepalived", "cups", "self", "cls", "e", "z", "i",
}
PUBLIC_HOSTS = {"github.com", "ghcr.io", "example.invalid", "example.com", "example.org", "pwg.org",
                "www.pwg.org", "openprinting.github.io", "localhost"}
_KEEP_IPS = {"0.0.0.0", "127.0.0.1", "::", "::1", "255.255.255.255"}
_STOPWORDS = {
    "admin", "administrator", "root", "spool", "lp", "lpadmin", "cups", "print", "printer", "printers",
    "user", "users", "guest", "anonymous", "system", "localhost", "spoolcenter", "local", "server",
    "domain", "group", "groups", "users", "drucker", "example", "invalid", "private", "public", "loopback",
    "link", "redacted", "test", "none", "true", "false", "default", "the", "and", "com", "org", "net",
    "intern", "internal", "lan", "home", "corp", "http", "https", "ipp", "ipps", "ldap", "ldaps", "socket",
    "error", "warning", "info", "debug", "starting", "active", "standby", "master",
}


class Anonymizer:
    """Replaces identifying parts of texts by stable pseudonyms (within one package)."""

    def __init__(self, keep_words: set[str] | None = None) -> None:
        self._map: dict[tuple[str, str], str] = {}
        self._count: dict[str, int] = {}
        self._words: dict[str, str] = {}             # lower-case word -> category
        self._values: dict[str, str] = {}            # lower-case whole value -> category (e.g. "a.user")
        self._keep = {w.lower() for w in (keep_words or set())} | _STOPWORDS

    def add(self, category: str, value: Any) -> None:
        """Remember an identifying value: its words are replaced wherever they occur."""
        if not value or not isinstance(value, str):
            return
        if value.lower() not in self._keep:
            self._values.setdefault(value.lower(), category)
        for m in _EMAIL.finditer(value):
            self.pseudonym("email", m.group(0))
        for word in _WORD.findall(value):
            w = word.lower().strip("-$")
            if w in self._keep or w in self._words or len(w) < 3 or (w.isdigit() and len(w) < 6):
                continue
            self._words[w] = category

    def pseudonym(self, category: str, value: str) -> str:
        key = (category, value.lower())
        if key not in self._map:
            n = self._count[category] = self._count.get(category, 0) + 1
            self._map[key] = f"{category}-{n}"
        return self._map[key]

    def ip(self, value: str, suffix: str = "") -> str | None:
        try:
            addr = ipaddress.ip_address(value)
        except ValueError:
            return None
        if value in _KEEP_IPS:
            return value + suffix
        kind = ("loopback" if addr.is_loopback else "link-local" if addr.is_link_local
                else "private" if addr.is_private else "public")
        return f"{self.pseudonym('ip', addr.compressed)}{suffix} ({kind})"

    def host(self, value: str) -> str:
        if not value:
            return value
        bare = value.strip("[]")
        as_ip = self.ip(bare)
        if as_ip is not None:
            return as_ip
        if bare.lower() in PUBLIC_HOSTS:
            return bare
        return self.pseudonym("host", bare)

    def scrub(self, value: Any) -> str:
        if value is None:
            return ""
        s = str(value)
        if not s:
            return s
        # printer UUIDs stay readable (they appear in Windows device IDs): set them aside first
        kept: list[str] = []

        def park(m: re.Match[str]) -> str:
            kept.append(m.group(0))
            return f"\x00{len(kept) - 1}\x00"
        s = _UUID.sub(park, s)
        s = _PAIRING.sub("<redacted>", s)
        s = _SETUP_CODE.sub("<redacted>", s)
        s = _EMAIL.sub(lambda m: self.pseudonym("email", m.group(0)) + "@example.invalid", s)
        s = _URL.sub(lambda m: m.group(1) + ("user@" if m.group(2) else "") + self._url_host(m.group(3)), s)
        s = _DN_PART.sub(lambda m: f"{m.group(1)}={self.pseudonym('dn', m.group(2).strip())}", s)
        s = _DOMAIN_USER.sub(lambda m: f"{self.pseudonym('host', m.group(1))}\\{self.pseudonym('user', m.group(2))}", s)
        s = _IPV4.sub(lambda m: self.ip(m.group(1), m.group(2) or "") or m.group(0), s)
        s = _IPV6.sub(self._ipv6, s)
        s = _FQDN.sub(self._fqdn, s)
        s = _LONG_TOKEN.sub(lambda m: "<redacted>" if sum(c.isdigit() for c in m.group(0)) >= 4 else m.group(0), s)
        s = self._replace_words(s)
        return re.sub("\x00(\\d+)\x00", lambda m: kept[int(m.group(1))], s) if kept else s

    def _url_host(self, host: str) -> str:
        if host.startswith("[") or self.ip(host) is not None or "." in host or host.lower() == "localhost":
            return self.host(host)
        return host if host.lower() in self._keep else self.pseudonym("host", host)

    def _ipv6(self, m: re.Match[str]) -> str:
        if m.group(1).count(":") < 2:
            return m.group(0)
        return self.ip(m.group(1), m.group(2) or "") or m.group(0)

    def _fqdn(self, m: re.Match[str]) -> str:
        name = m.group(1)
        if self._values.get(name.lower(), "host") != "host":   # e.g. the user name "first.last"
            return self.pseudonym(self._values[name.lower()], name)
        labels = name.lower().split(".")
        if name.lower() in PUBLIC_HOSTS or labels[-1] in _FILE_ENDINGS or labels[0] in _MODULE_HEADS:
            return name
        if re.match(r"^(?:ip|host|user|email|dn)-\d+$", labels[0]):  # already a pseudonym
            return name
        return self.pseudonym("host", name)

    def _replace_words(self, s: str) -> str:
        if not self._words:
            return s

        def repl(m: re.Match[str]) -> str:
            word = m.group(0)
            category = self._words.get(word.lower().strip("-$"))
            return word if category is None else self.pseudonym(category, word)
        return _WORD.sub(repl, s)


# --- collecting ---------------------------------------------------------------------------------------

def _safe(fn: Callable[[], Any], anon: Anonymizer) -> Any:
    try:
        return fn()
    except Exception as exc:  # a diagnosis must not fail because one part fails
        return {"error": f"{type(exc).__name__}: {anon.scrub(exc)}"[:300]}


def _iso(ts: float | int | None) -> str | None:
    if not ts:
        return None
    return datetime.fromtimestamp(float(ts), timezone.utc).isoformat(timespec="seconds")


def _proc_start(pid: str) -> float | None:
    """Start time of a process (seconds since the epoch)."""
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii") as f:
            fields = f.read().rsplit(")", 1)[1].split()
        with open("/proc/stat", encoding="ascii") as f:
            btime = next(int(ln.split()[1]) for ln in f if ln.startswith("btime"))
        return btime + int(fields[19]) / os.sysconf("SC_CLK_TCK")
    except (OSError, StopIteration, IndexError, ValueError):
        return None


def processes() -> dict[str, int]:
    """How many processes of each service run (container: all of them are ours)."""
    wanted = {"cupsd": "cupsd", "avahi-daemon": "avahi", "dbus-daemon": "dbus", "keepalived": "keepalived"}
    count = {v: 0 for v in wanted.values()} | {"web-interface": 0}
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                argv = f.read(4096).split(b"\0")
        except OSError:
            continue
        name = os.path.basename(argv[0].decode("utf-8", "replace").split(":")[0]) if argv and argv[0] else ""
        if name in wanted:
            count[wanted[name]] += 1
        elif b"app.serve" in argv:
            count["web-interface"] += 1
    return count


def _meminfo() -> dict[str, int]:
    out: dict[str, int] = {}
    try:
        with open("/proc/meminfo", encoding="ascii") as f:
            for line in f:
                key, _, rest = line.partition(":")
                if key in ("MemTotal", "MemAvailable"):
                    out[key] = int(rest.split()[0]) * 1024
    except (OSError, ValueError):
        pass
    return out


def _os_name() -> str:
    try:
        with open("/etc/os-release", encoding="utf-8") as f:
            for line in f:
                if line.startswith("PRETTY_NAME="):
                    return line.split("=", 1)[1].strip().strip('"')
    except OSError:
        pass
    return platform.system()


def _versions() -> dict[str, str]:
    from importlib import metadata
    out = {}
    for pkg in ("fastapi", "starlette", "uvicorn", "pydantic", "ldap3"):
        try:
            out[pkg] = metadata.version(pkg)
        except metadata.PackageNotFoundError:
            out[pkg] = ""
    return out


def _debian_versions(names: tuple[str, ...] = ("cups", "cups-filters", "avahi-daemon", "keepalived",
                                                  "printer-driver-hpcups", "ghostscript", "openssl")) -> dict[str, str]:
    """Versions of the image's system packages (from dpkg's status file, nothing is run)."""
    out: dict[str, str] = {}
    try:
        with open("/var/lib/dpkg/status", encoding="utf-8", errors="replace") as f:
            block: dict[str, str] = {}
            for line in list(f) + ["\n"]:
                if line.strip():
                    key, _, value = line.partition(":")
                    if key in ("Package", "Version", "Status"):
                        block[key] = value.strip()
                    continue
                if block.get("Package") in names and "installed" in block.get("Status", ""):
                    out[block["Package"]] = block.get("Version", "")
                block = {}
    except OSError:
        pass
    return out


def _cups_server_header(socket_path: str) -> str:
    from . import ipp
    conn = ipp._UnixHTTPConnection(socket_path, 3)
    try:
        conn.request("GET", "/", headers={"Host": "localhost"})
        resp = conn.getresponse()
        resp.read(65536)
        return str(resp.getheader("Server") or "")
    finally:
        conn.close()


def health_probe(port: int) -> dict[str, Any]:
    """What the container health check does (docker/cluster-check.sh), with the details."""
    # the server's own (often self-signed) certificate, asked locally – like cluster-check.sh
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx))
    tries = []
    for scheme in ("https", "http"):
        start = time.monotonic()
        entry: dict[str, Any] = {"url": f"{scheme}://127.0.0.1:{port}/healthz"}
        try:
            with opener.open(entry["url"], timeout=3) as resp:
                entry.update(status=resp.status, body=resp.read(100).decode("ascii", "replace"))
        except urllib.error.HTTPError as exc:
            entry.update(status=exc.code, body=exc.read(100).decode("ascii", "replace"))
        except ssl.SSLError as exc:
            entry["error"] = f"TLS: {exc.reason or exc}"
        except Exception as exc:
            entry["error"] = f"{type(exc).__name__}: {getattr(exc, 'reason', '') or exc}"
        entry["ms"] = int((time.monotonic() - start) * 1000)
        tries.append(entry)
        if "status" in entry or not str(entry.get("error", "")).startswith("TLS"):
            break
    ok = any(t.get("status") == 200 for t in tries)
    result: dict[str, Any] = {"ok": ok, "tries": tries}
    if os.path.exists(HEALTH_SCRIPT):
        start = time.monotonic()
        try:
            rc = subprocess.run([HEALTH_SCRIPT, str(port)], executable=HEALTH_SCRIPT, capture_output=True,
                                timeout=15, check=False).returncode
        except subprocess.TimeoutExpired:
            rc = -1
        result["script"] = {"exit_code": rc, "ms": int((time.monotonic() - start) * 1000)}
    return result


def _printer_attrs(cups: Any, name: str) -> dict[str, Any]:
    from . import ipp
    attrs = ipp.std_operation_attrs(f"ipp://localhost/printers/{name}")
    attrs.append((ipp.TAG_KEYWORD, "requested-attributes", [
        "printer-device-id", "printer-uuid", "sides-supported", "media-source-supported", "color-supported",
        "printer-make-and-model"]))
    resp = cups._request(f"/printers/{name}", ipp.OP_GET_PRINTER_ATTRIBUTES, attrs, timeout=5)
    pa = resp.first(ipp.TAG_PRINTER)
    return {k: pa.get(k) for k in ("printer-device-id", "printer-uuid", "sides-supported",
                                   "media-source-supported", "color-supported", "printer-make-and-model")}


def device_id_complete(device_id: str) -> bool:
    fields = {}
    for part in (device_id or "").split(";"):
        key, sep, value = part.partition(":")
        if sep and value.strip():
            fields[key.strip().upper()] = value.strip()
    return bool((fields.get("MFG") or fields.get("MANUFACTURER")) and (fields.get("MDL") or fields.get("MODEL")))


def _printers(m: Any, anon: Anonymizer) -> list[dict[str, Any]]:
    from . import device, ipp
    out = []
    for p in m.CUPS.printers():
        meta = m.DB.queue_meta(p["name"]) or {}
        entry: dict[str, Any] = {
            "name": p["name"], "display": p["display"], "location_set": bool(p["location"]),
            "device_uri": anon.scrub(p["device_uri"]), "driver": meta.get("driver", ""),
            # the driver can name the printer's Bonjour address ("driverless:ipps://NAME._ipps._tcp.local/")
            "driver_name": anon.scrub(p["model"]), "driver_ppd": anon.scrub(meta.get("ppd", "")),
            "model": anon.scrub(meta.get("model", "")),
            "generation": m.DB.queue_generation(p["name"]), "ad_groups": len(m.DB.queue_groups(p["name"])),
            "state": p["state"], "reasons": device.current_reasons(p, m.last_answer(p["name"])),
            "message": anon.scrub(p["message"]), "shared": p["shared"], "accepting": p["accepting"],
            "queued": p["queued"], "is_class": p["is_class"],
        }
        if not p["is_class"]:
            try:
                attrs = _printer_attrs(m.CUPS, p["name"])
                entry.update(
                    device_id=anon.scrub(attrs.get("printer-device-id") or ""),
                    device_id_complete=device_id_complete(str(attrs.get("printer-device-id") or "")),
                    uuid=str(attrs.get("printer-uuid") or ""),
                    sides=ipp.as_list(attrs.get("sides-supported")),
                    trays=len(ipp.as_list(attrs.get("media-source-supported"))),
                    color=bool(attrs.get("color-supported")))
            except Exception as exc:
                entry["attributes_error"] = anon.scrub(exc)[:200]
            try:
                entry["defaults"] = m.queue_defaults(p["name"])
            except Exception as exc:
                entry["defaults_error"] = anon.scrub(exc)[:200]
        out.append(entry)
    return out


def _jobs(m: Any) -> dict[str, Any]:
    now = time.time()
    active = m.CUPS.jobs("not-completed", limit=1000)
    done = m.CUPS.jobs("completed", limit=2000)
    by_state: dict[str, int] = {}
    for j in active:
        by_state[j["state"]] = by_state.get(j["state"], 0) + 1
    week = [j for j in done if j["completed"] and now - j["completed"] < 7 * 86400]
    failed: dict[str, int] = {}
    reasons: dict[str, int] = {}
    for j in week:
        if j["state"] in ("aborted", "canceled"):
            key = f"{j['printer']} ({j['state']})"
            failed[key] = failed.get(key, 0) + 1
            for r in j["reasons"]:
                reasons[r] = reasons.get(r, 0) + 1
    return {
        "active": len(active), "active_by_state": by_state,
        "waiting_over_1h": sum(1 for j in active if j["created"] and now - j["created"] > 3600
                               and j["state"] in ("pending", "held")),
        "completed_7d": sum(1 for j in week if j["state"] == "completed"),
        "failed_7d": failed, "failed_reasons_7d": reasons,
    }


def _tls(m: Any, anon: Anonymizer) -> dict[str, Any]:
    from . import tls
    if not m.CFG.web_https:
        return {"https": False}
    certs = tls.CERTS or tls.Certificates(os.path.join(m.CFG.data_dir, "tls"))
    info = certs.info()
    for name in info.get("names") or []:
        anon.add("host", name)
    left = int((info["expires"] - time.time()) // 86400) if info.get("expires") else None
    return {"https": True, "own": info.get("own"), "self_signed": info.get("self_signed"),
            "subject": anon.scrub(info.get("subject", "")), "issuer": anon.scrub(info.get("issuer", "")),
            "names": [anon.scrub(n) for n in info.get("names") or []],
            "not_before": info.get("not_before"), "not_after": info.get("not_after"), "days_left": left}


def _cluster(m: Any, anon: Anonymizer, web: bool) -> dict[str, Any]:
    from . import cluster
    c = m.CLUSTER.get()
    state, detail = cluster.local_state()
    out: dict[str, Any] = {"configured": c.configured, "local_state": state, "detail": anon.scrub(detail),
                           "net_admin": cluster.net_admin_available()}
    if not c.configured:
        return out
    try:
        own = cluster.own_ip_towards(c.peer_ip or c.vip)
    except OSError:
        own = ""
    out.update(role=c.role, enabled=c.enabled, waiting=c.waiting, name=c.name, router_id=c.router_id,
               sync_interval=c.sync_interval, peer=anon.scrub(c.peer_display), vip=anon.scrub(c.vip_cidr),
               own_ip=anon.scrub(own), vip_in_own_network=bool(own) and cluster.in_vip_net(own, c.vip_cidr),
               ready=os.path.exists(m.CLUSTER.ready_path()), revision=m.config_revision())
    if web:
        sync = m.SYNC.as_dict()
        out["sync"] = {"peer_reachable": sync["peer_reachable"], "peer_state": sync["peer_state"],
                       "peer_version": sync["peer_version"], "peer_revision": sync["peer_revision"],
                       "last_contact": _iso(sync["last_contact"]), "last_sync": _iso(sync["last_sync"]),
                       "last_error": anon.scrub(sync["last_error"]),
                       "last_changes": len(sync["last_report"])}
    return out


def _database(m: Any) -> dict[str, Any]:
    tables = [r["name"] for r in m.DB.all("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    counts = {}
    for t in tables:
        if re.fullmatch(r"[a-z_]+", t):
            counts[t] = int(m.DB.one(f"SELECT COUNT(*) AS n FROM {t}")["n"])  # noqa: S608 – names from sqlite_master
    check = m.DB.one("PRAGMA quick_check")
    path = os.path.join(m.CFG.data_dir, "spoolcenter.db")
    return {"quick_check": str(check[0]) if check else "", "rows": counts,
            "size": os.path.getsize(path) if os.path.exists(path) else None,
            "config_revision": m.config_revision()}


def _templates(m: Any, printer_names: set[str]) -> list[dict[str, Any]]:
    out = []
    for t in m.DB.templates():
        missing = [p for p in t.get("printers", []) if p not in printer_names]
        out.append({"name": t["name"], "printers": len(t.get("printers", [])), "missing": missing,
                    "default_set": bool(t.get("default")), "remove_unlisted": t.get("remove_unlisted")})
    return out


def _environment(anon: Anonymizer) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in sorted(ENV_SHOW | ENV_ANON | ENV_MASK):
        value = os.environ.get(key)
        if value is None:
            continue
        if key in ENV_MASK:
            out[key] = "<set>" if value.strip() else ""
        elif key in ENV_ANON:
            out[key] = anon.scrub(value)
        else:
            out[key] = value[:200]
    return out


def _settings(m: Any, anon: Anonymizer) -> dict[str, Any]:
    st = m.DB.get_settings()
    out = {k: (anon.scrub(v) if k in SETTINGS_ANON else v) for k, v in st.items()
           if k in SETTINGS_SHOW | SETTINGS_ANON}
    out.update({k: len(v) if isinstance(v, list) else 0 for k, v in st.items() if k in SETTINGS_COUNT})
    return out


def _auth(m: Any) -> dict[str, Any]:
    admin = m.DB.one("SELECT updated FROM admin WHERE id = 1")
    now = int(time.time())
    sessions = m.DB.one("SELECT COUNT(*) AS n FROM sessions WHERE last_seen > ?", (now - 86400,))
    from . import addir
    conf = addir.current(m.CFG, m.DB)
    return {"local_admin": bool(admin), "active_directory": conf.login_enabled, "ad_source": conf.source,
            "ad_mode": conf.mode if conf.source else "", "ad_service_account": conf.directory_enabled,
            "ad_tls_verify": conf.verify, "ad_ca": bool(conf.ca_file), "ad_dcs": len(conf.hosts),
            "sessions_24h": int(sessions["n"]) if sessions else 0,
            "oidc": bool(m.AUTH.oidc_conf()), "api_tokens": len(m.AUTH.tokens())}


def _storage(m: Any) -> dict[str, Any]:
    usage = shutil.disk_usage(m.CFG.data_dir)
    return {"total": usage.total, "free": usage.free, "percent_free": round(usage.free * 100 / usage.total, 1)
            if usage.total else None}


def _runtime(m: Any, anon: Anonymizer) -> dict[str, Any]:
    from . import config
    host = socket.gethostname()
    anon.add("host", host)
    start1 = _proc_start("1")
    me = _proc_start(str(os.getpid()))
    return {"spoolcenter": config.VERSION, "python": sys.version.split()[0], "packages": _versions(),
            "cups": _safe(lambda: _cups_server_header(m.CFG.cups_socket), anon),
            "system_packages": _debian_versions(), "os": _os_name(),
            "kernel": platform.release(), "machine": platform.machine(), "hostname": anon.host(host),
            "container_up_seconds": int(time.time() - start1) if start1 else None,
            "process_up_seconds": int(time.time() - me) if me else None,
            "time_zone": time.strftime("%Z %z"), "time_utc": _iso(time.time()), "uid": os.getuid(),
            "memory": _meminfo(), "cpus": os.cpu_count()}


# --- log ------------------------------------------------------------------------------------------------

_LOG_TIME = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")


def _read_tail(path: str, limit: int) -> list[str]:
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - 2_000_000))
            data = f.read()
    except OSError:
        return []
    return data.decode("utf-8", "replace").splitlines()[-limit:]


def log_lines(data_dir: str) -> tuple[list[str], list[str]]:
    """(program log, start log) – newest lines, oldest first, not yet anonymized."""
    base = os.path.join(data_dir, LOG_DIR, "spoolcenter.log")
    lines: list[str] = []
    for path in (base + ".2", base + ".1", base):
        lines += _read_tail(path, LOG_LINES)
    return lines[-LOG_LINES:], _read_tail(START_LOG, 500)


def log_stats(lines: list[str], now: float | None = None) -> dict[str, int]:
    now = now or time.time()
    stats = {"errors_24h": 0, "warnings_24h": 0}
    for line in lines:
        m = _LOG_TIME.match(line)
        if not m:
            continue
        try:
            ts = time.mktime(time.strptime(m.group(1), "%Y-%m-%d %H:%M:%S"))
        except ValueError:
            continue
        if now - ts > 86400:
            continue
        if " ERROR " in line or "spoolcenter: ERROR" in line or " CRITICAL " in line:
            stats["errors_24h"] += 1
        elif " WARNING " in line or "spoolcenter: WARNING" in line:
            stats["warnings_24h"] += 1
    return stats


# --- findings -------------------------------------------------------------------------------------------

def findings(report: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def add(code: str, level: str, **params: Any) -> None:
        out.append({"code": code, "level": level, "params": params})

    for section in ("health", "cups", "printers", "jobs", "tls", "cluster", "database", "storage", "auth"):
        value = report.get(section)
        if isinstance(value, dict) and set(value) == {"error"}:
            add("section_failed", "warn", section=section, detail=value["error"])
    if report.get("setup_open"):
        add("setup_open", "warn")
    health = report.get("health") or {}
    if isinstance(health, dict) and "tries" in health:
        script = health.get("script") or {}
        if not health.get("ok") or script.get("exit_code") not in (None, 0):
            last = health["tries"][-1] if health["tries"] else {}
            detail = last.get("error") or f"HTTP {last.get('status')} {last.get('body', '')}".strip()
            if script.get("exit_code") not in (None, 0):
                detail += f" (cluster-check.sh: {script.get('exit_code')})"
            add("health_failed", "error", detail=detail)
        else:
            ms = max([t.get("ms", 0) for t in health["tries"]] + [script.get("ms", 0)])
            if ms > SLOW_MS:
                add("health_slow", "warn", ms=ms)
    cups = report.get("cups") or {}
    if isinstance(cups, dict) and "alive" in cups:
        if not cups["alive"]:
            add("cups_down", "error")
        elif cups.get("ms", 0) > SLOW_MS:
            add("cups_slow", "warn", ms=cups["ms"])
    procs = report.get("processes") or {}
    env = report.get("environment") or {}
    clus = report.get("cluster") or {}
    if isinstance(procs, dict) and "cupsd" in procs:
        for name in ("cupsd", "web-interface"):
            if not procs.get(name):
                add("process_missing", "error", name=name)
        if clus.get("enabled") and clus.get("net_admin") and not procs.get("keepalived"):
            add("process_missing", "error", name="keepalived")
        if (env.get("BONJOUR", "true") in ("true", "1", "yes") and clus.get("local_state") in ("active", "off")
                and not procs.get("avahi")):
            add("process_missing", "warn", name="avahi (Bonjour)")
    printers = report.get("printers")
    if isinstance(printers, list):
        for p in printers:
            if p.get("is_class"):
                continue
            name = p["display"] or p["name"]
            if p.get("driver") == "raw" or (not p.get("driver") and p.get("driver_name") == "Local Raw Printer"):
                add("raw_queue", "info", printer=name)
            elif "device_id_complete" in p and not p["device_id_complete"]:
                add("device_id", "warn", printer=name)
            if p.get("driver") == "postscript":
                add("generic_ps", "info", printer=name)
            if p.get("state") == "stopped":
                add("printer_stopped", "warn", printer=name)
            if not p.get("accepting", True):
                add("printer_rejecting", "warn", printer=name)
            reasons = [r for r in p.get("reasons", []) if r != "cups-insecure-filter-warning"]
            errors = [r for r in reasons if r.endswith("-error")]
            notes = [r for r in reasons if r.endswith(("-warning", "-report"))]   # e.g. toner-low-warning
            if errors:
                add("printer_reasons", "warn", printer=name, reasons=", ".join(errors[:5]))
            if notes:
                add("printer_reasons", "info", printer=name, reasons=", ".join(notes[:5]))
    jobs = report.get("jobs") or {}
    if isinstance(jobs, dict) and "active" in jobs:
        if jobs.get("waiting_over_1h"):
            add("jobs_waiting", "warn", n=jobs["waiting_over_1h"])
        failed = jobs.get("failed_7d") or {}
        n = sum(v for k, v in failed.items() if k.endswith("(aborted)"))
        if n:
            add("jobs_failed", "warn", n=n, printers=", ".join(k.rsplit(" (", 1)[0] for k in failed
                                                               if k.endswith("(aborted)")))
    tls = report.get("tls") or {}
    if isinstance(tls, dict) and "https" in tls:
        if not tls["https"]:
            add("https_off", "info")
        elif tls.get("days_left") is None:
            add("tls_missing", "error")
        elif tls["days_left"] < 0:
            add("tls_expired", "error")
        elif tls.get("own") and tls["days_left"] < 30:
            add("tls_expiring", "warn", days=tls["days_left"])
        if (report.get("settings") or {}).get("encrypted_only") and tls["https"] and not tls.get("own"):
            add("only_self_signed", "warn")
    saver = report.get("auto_backup") or {}
    if saver.get("enabled") and saver.get("error"):
        add("auto_backup", "warn", error=saver["error"])
    for e in (report.get("config_file") or {}).get("errors") or []:
        add("config_file", "error", error=e)
    if isinstance(clus, dict) and clus.get("configured"):
        state = clus.get("local_state")
        if state == "nocap" or (clus.get("enabled") and not clus.get("net_admin")):
            add("cluster_nocap", "error")
        elif state in ("fault", "conflict", "stopped"):
            add("cluster_state", "error", state=state, detail=clus.get("detail") or "")
        if clus.get("waiting"):
            add("cluster_waiting", "info")
        sync = clus.get("sync") or {}
        if clus.get("enabled") and sync:
            if not sync.get("peer_reachable"):
                add("cluster_peer", "error")
            elif sync.get("peer_version") and sync["peer_version"] != (report.get("runtime") or {}).get("spoolcenter"):
                add("cluster_versions", "warn", own=(report.get("runtime") or {}).get("spoolcenter"),
                    peer=sync["peer_version"])
            if sync.get("last_error"):
                add("cluster_sync", "warn", error=sync["last_error"])
    if any(env.get(k) for k in ENV_MASK):
        add("old_env", "warn")
    storage = report.get("storage") or {}
    if isinstance(storage, dict) and storage.get("free") is not None:
        if storage["free"] < 1024 ** 3:   # jobs are spooled in the data folder
            add("disk_low", "error" if storage["free"] < 200 * 1024 ** 2 else "warn",
                free=f"{storage['free'] // 1024 ** 2} MB", percent=storage.get("percent_free"))
    stats = report.get("log_stats") or {}
    if stats.get("errors_24h"):
        add("log_errors", "warn", n=stats["errors_24h"])
    db = report.get("database") or {}
    if isinstance(db, dict) and db.get("quick_check") not in (None, "ok"):
        add("db_broken", "error", detail=db["quick_check"])
    for t in report.get("templates") or []:
        if isinstance(t, dict) and t.get("missing"):
            add("template_missing", "info", template=t["name"], printers=", ".join(t["missing"]))
    out.sort(key=lambda f: LEVELS.index(f["level"]))
    return out


def with_texts(found: list[dict[str, Any]], lang: str) -> list[dict[str, Any]]:
    return [{**f, "text": text(f["code"], lang, **f["params"])} for f in found]


# --- the package ----------------------------------------------------------------------------------------

def collect(m: Any, web: bool = True, with_log: bool = True) -> tuple[dict[str, Any], list[str]]:
    """The report (anonymized) and the log lines (anonymized). m = the app.main module."""
    keep = set()
    try:
        printers_raw = m.CUPS.printers()
        for p in printers_raw:
            keep.update(w.lower() for w in _WORD.findall(p["name"] + " " + p["display"]))
    except Exception:
        printers_raw = []
    anon = Anonymizer(keep)
    # known identifying values first, so they are replaced everywhere (also in the log)
    for value in (m.CFG.ldap_url, m.CFG.ldap_domain, m.CFG.ldap_base_dn, m.CFG.ldap_admin_group):
        anon.add("dn" if "=" in (value or "") else "host", value)
    try:   # AD settings of the web interface
        from . import addir
        conf = addir.current(m.CFG, m.DB)
        for value in conf.hosts + [conf.domain, conf.base_dn, conf.admin_group] + \
                (m.DB.get_settings().get("group_ous") or []):
            anon.add("dn" if "=" in (value or "") else "host", value)
        anon.add("user", conf.bind_user)
    except Exception:
        pass
    anon.add("host", m.DB.get_settings().get("public_host", ""))
    try:
        import urllib.parse
        anon.add("host", urllib.parse.urlsplit((m.AUTH.oidc_conf() or {}).get("issuer", "")).hostname or "")
    except Exception:
        pass
    try:
        row = m.DB.one("SELECT username FROM admin WHERE id = 1")
        if row:
            anon.add("user", row["username"])
        for row in m.DB.all("SELECT DISTINCT username FROM sessions"):
            anon.add("user", row["username"])
    except Exception:
        pass
    try:
        for j in m.CUPS.jobs("all", limit=2000):
            anon.add("user", j["user"])
            anon.add("host", j["host"])
    except Exception:
        pass
    report: dict[str, Any] = {"format": FORMAT, "created": _iso(time.time()), "source": "web" if web else "command"}
    report["runtime"] = _safe(lambda: _runtime(m, anon), anon)
    report["environment"] = _safe(lambda: _environment(anon), anon)
    report["settings"] = _safe(lambda: _settings(m, anon), anon)
    report["processes"] = _safe(processes, anon)

    def cups_state() -> dict[str, Any]:
        start = time.monotonic()
        alive = m.CUPS.alive()
        return {"alive": alive, "ms": int((time.monotonic() - start) * 1000), "queues": len(printers_raw)}
    report["cups"] = _safe(cups_state, anon)
    report["health"] = _safe(lambda: health_probe(m.CFG.web_port), anon)
    report["printers"] = _safe(lambda: _printers(m, anon), anon)
    report["jobs"] = _safe(lambda: _jobs(m), anon)
    report["tls"] = _safe(lambda: _tls(m, anon), anon)
    report["auto_backup"] = _safe(lambda: m.SAVER.view(), anon)
    report["config_file"] = _safe(lambda: m.FILE.view(), anon)
    report["cluster"] = _safe(lambda: _cluster(m, anon, web), anon)
    report["auth"] = _safe(lambda: _auth(m), anon)
    report["setup_open"] = isinstance(report["auth"], dict) and report["auth"].get("local_admin") is False \
        and not report["auth"].get("active_directory") and not report["auth"].get("oidc")
    report["database"] = _safe(lambda: _database(m), anon)
    report["templates"] = _safe(lambda: _templates(m, {p["name"] for p in printers_raw}), anon)
    report["storage"] = _safe(lambda: _storage(m), anon)
    program, start = log_lines(m.CFG.data_dir) if with_log else ([], [])
    # Lines of older versions recorded the text typed as user name on a failed sign-in (often a password)
    program = [_OLD_FAILED.sub("Failed login from", ln) for ln in program]
    for ln in program:
        # AD accounts whose sessions have already ended are only known from the log
        hit = _LOG_USER.search(ln)
        if hit:
            anon.add("user", next(g for g in hit.groups() if g))
    report["log_stats"] = log_stats(program + start)
    report["findings"] = findings(report)
    log: list[str] = []
    if with_log:
        log = ["=== program log (newest last) ==="] + [anon.scrub(ln)[:2000] for ln in program]
        start = [_CERT_NAMES.sub(lambda h: h.group(1) + " ".join(anon.host(n) for n in h.group(2).split()), ln)
                 for ln in start]
        log += ["", "=== container start (this run) ==="] + [anon.scrub(ln)[:2000] for ln in start]
    report["findings"] = [{**f, "params": {k: anon.scrub(v) if isinstance(v, str) else v
                                           for k, v in f["params"].items()}} for f in report["findings"]]
    return report, log


def summary_text(report: dict[str, Any], lang: str) -> str:
    de = lang == "de"
    rt = report.get("runtime") if isinstance(report.get("runtime"), dict) else {}
    lines = [("Spool Center – Diagnose" if de else "Spool Center – diagnostics"),
             f"{'Version' if de else 'Version'}: {rt.get('spoolcenter', '?')}   "
             f"{'Erstellt' if de else 'Created'}: {report.get('created')} UTC", ""]
    found = report.get("findings") or []
    if not found:
        lines.append(text("all_ok", lang))
    for f in found:
        label = LEVEL_NAMES[f["level"]][1 if de else 0]
        lines.append(f"[{label}] {text(f['code'], lang, **f['params'])}")
    lines += ["", "Drucker" if de else "Printers"]
    printers = report.get("printers") if isinstance(report.get("printers"), list) else []
    for p in printers:
        did = ("–" if p.get("driver") == "raw" or "device_id_complete" not in p else
               "ok" if p["device_id_complete"] else ("unvollständig" if de else "incomplete"))
        lines.append(f"  {p['name']}: {p['state']}, {p.get('driver') or '?'} ({p.get('driver_name', '')}), "
                     f"{'Gerätekennung' if de else 'device ID'} {did}, {', '.join(p.get('sides') or []) or '–'}")
    clus = report.get("cluster") if isinstance(report.get("cluster"), dict) else {}
    lines += ["", ("Redundanz: " if de else "Redundancy: ") +
              (f"{clus.get('role')} / {clus.get('local_state')}" if clus.get("configured") else
               ("nicht eingerichtet" if de else "not set up"))]
    health = report.get("health") if isinstance(report.get("health"), dict) else {}
    lines.append(("Gesundheitscheck: " if de else "Health check: ") + ("ok" if health.get("ok") else
                                                                       ("FEHLER" if de else "FAILED")))
    return "\n".join(lines) + "\n"


README_EN = """Spool Center – diagnostic package

summary.txt      findings and the most important facts
diagnose.json    everything in detail (structure: "format" {format})
log.txt          newest lines of the program log and of the container start

Anonymized: IP addresses, host and domain names, e-mail addresses, AD paths and user names are
replaced by placeholders such as ip-2 (private) or host-1 – the same value always gets the same
placeholder within this package.
Kept on purpose: queue and display names of the printers, printer models and drivers, printer UUIDs.
Never included: passwords, keys, the pairing code, the setup code, document names, user names of
print jobs, printer locations, the AD groups of printers (only their number), the certificate
fingerprint.
Nothing is sent anywhere by itself – you decide whom you give this file to.
"""
README_DE = """Spool Center – Diagnosepaket

summary.txt      Befunde und das Wichtigste auf einen Blick
diagnose.json    alle Einzelheiten (Aufbau: "format" {format})
log.txt          die neuesten Zeilen des Programmprotokolls und des Containerstarts

Anonymisiert: IP-Adressen, Rechner- und Domänennamen, E-Mail-Adressen, AD-Pfade und Benutzernamen
sind durch Platzhalter wie ip-2 (private) oder host-1 ersetzt – derselbe Wert bekommt in diesem Paket
immer denselben Platzhalter.
Bewusst enthalten: Warteschlangen- und Anzeigenamen der Drucker, Druckermodelle und Treiber,
Drucker-UUIDs.
Nie enthalten: Passwörter, Schlüssel, der Kopplungscode, der Einrichtungscode, Dokumentnamen,
Benutzernamen von Druckaufträgen, Standorte der Drucker, AD-Gruppen der Drucker (nur ihre
Anzahl), der Fingerabdruck des Zertifikats.
Es wird nichts von selbst verschickt – du entscheidest, wem du diese Datei gibst.
"""


def build_zip(m: Any, lang: str, web: bool = True) -> tuple[bytes, str]:
    report, log = collect(m, web=web)
    report["findings"] = with_texts(report["findings"], lang)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", (README_DE if lang == "de" else README_EN).format(format=FORMAT))
        z.writestr("summary.txt", summary_text(report, lang))
        z.writestr("diagnose.json", json.dumps(report, indent=2, ensure_ascii=False, default=str))
        z.writestr("log.txt", "\n".join(log) + "\n")
    return buf.getvalue(), f"spoolcenter-diagnose-{stamp}.zip"


def main(argv: list[str] | None = None) -> int:
    """spoolcenter-diagnose [--zip] [--lang de|en]"""
    args = list(sys.argv[1:] if argv is None else argv)
    lang = "de" if os.environ.get("LANG", "").lower().startswith("de") else "en"
    if "--lang" in args:
        i = args.index("--lang")
        lang = "de" if args[i + 1:i + 2] == ["de"] else "en"
        del args[i:i + 2]
    unknown = [a for a in args if a != "--zip"]
    if unknown:
        print("usage: spoolcenter-diagnose [--zip] [--lang de|en]", file=sys.stderr)
        return 2
    if "--zip" in args and sys.stdout.isatty():
        print("--zip writes the ZIP file to standard output: redirect it, e.g.\n"
              "  docker exec spoolcenter spoolcenter-diagnose --zip > spoolcenter-diagnose.zip",
              file=sys.stderr)
        return 2
    import logging
    logging.disable(logging.CRITICAL)   # the module import logs; the output here is the package
    from . import main as m
    if "--zip" in args:
        data, _ = build_zip(m, lang, web=False)
        sys.stdout.buffer.write(data)
        sys.stdout.flush()
        return 0
    report, _ = collect(m, web=False, with_log=True)
    sys.stdout.write(summary_text(report, lang))
    return 0


if __name__ == "__main__":
    sys.exit(main())
