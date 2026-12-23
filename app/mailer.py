"""E-mails about the printers: a report by schedule and a message as soon as supplies run low or a printer has a fault.

Settings in the internal value "mail", what was sent already in "mail_state". With redundancy only the active server
sends. The mails contain printers, their state and counters – never anything about print jobs or users.
"""

from __future__ import annotations

import html
import logging
import re
import smtplib
import ssl
import threading
import time
from datetime import datetime, timedelta
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from typing import Any

from .i18n import AppError

log = logging.getLogger("spoolcenter")

KEY, STATE = "mail", "mail_state"
ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?", re.ASCII)
HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.:-]{0,251}[A-Za-z0-9])?", re.ASCII)
REPORTS = ("off", "daily", "weekly", "monthly")
MAX_RECIPIENTS = 10
RETRY = 15 * 60
LATE = 24 * 3600                    # a report missed by more than this (server was off) is left out
SINGLE = 10                         # more printers than this at once: one mail for all of them
DEFAULTS: dict[str, Any] = {
    "host": "", "port": 587, "security": "starttls", "verify": True, "username": "", "password": "", "sender": "",
    "recipients": [], "report": "off", "weekday": 0, "hour": 7, "supplies": False, "threshold": 10, "faults": False,
    "lang": "en"}

# what counts as a fault: (words in printer-state-reasons, English, German)
FAULTS = [("media-jam", "Paper jam", "Papierstau"), ("media-empty", "Paper empty", "Papier leer"),
          ("media-needed", "Paper needed", "Papier fehlt"), ("door-open", "Door open", "Klappe offen"),
          ("cover-open", "Cover open", "Abdeckung offen"), ("input-tray-missing", "Paper tray missing", "Papierfach fehlt"),
          ("output-area-full", "Output tray full", "Ausgabefach voll"), ("toner-empty", "Toner empty", "Toner leer"),
          ("marker-supply-empty", "Supplies empty", "Verbrauchsmaterial leer"),
          ("marker-waste-full", "Waste toner container full", "Resttonerbehälter voll"),
          ("marker-waste-almost-full", "Waste toner container almost full", "Resttonerbehälter fast voll"),
          ("opc-life-over", "Drum worn out", "Trommel verbraucht"), ("opc-near-eol", "Drum almost worn out", "Trommel fast verbraucht"),
          ("fuser-over-temp", "Fuser too hot", "Fixiereinheit zu heiß"), ("fuser-under-temp", "Fuser too cold", "Fixiereinheit zu kalt"),
          ("interlock-error", "Device error", "Gerätefehler"), ("shutdown", "Switching off", "Schaltet ab")]


def clean(data: dict[str, Any], old: dict[str, Any] | None = None) -> dict[str, Any]:
    old = old or {}
    out = {**DEFAULTS, **{k: data[k] for k in DEFAULTS if k in data}}
    for key in ("host", "username", "password", "sender"):
        value = out[key] if isinstance(out[key], str) else ""
        if len(value) > 255 or not value.isprintable():
            raise AppError("mail_invalid")
        out[key] = value if key == "password" else value.strip()
    if not HOST.fullmatch(out["host"]):
        raise AppError("mail_host_invalid")
    if not isinstance(out["port"], int) or not 1 <= out["port"] <= 65535:
        raise AppError("port_invalid")
    recipients = list(dict.fromkeys(str(r).strip() for r in out["recipients"] if str(r).strip()))
    for address in (out["sender"], *recipients):
        if not ADDRESS.fullmatch(address):
            raise AppError("mail_address_invalid", address=address[:80] or "?")
    if not 1 <= len(recipients) <= MAX_RECIPIENTS:
        raise AppError("mail_recipients", n=MAX_RECIPIENTS)
    out["recipients"] = recipients
    if out["security"] not in ("starttls", "tls", "none") or out["report"] not in REPORTS or out["lang"] not in ("en", "de"):
        raise AppError("mail_invalid")
    for key, low, high in (("weekday", 0, 6), ("hour", 0, 23), ("threshold", 1, 50)):
        if not isinstance(out[key], int) or not low <= out[key] <= high:
            raise AppError("mail_invalid")
    for key in ("verify", "supplies", "faults"):
        out[key] = bool(out[key])
    if out["username"]:
        if not out["password"] and old.get("password"):
            # the stored password goes only to the server and account it was entered for
            same = all(old.get(k) == out[k] for k in ("host", "port", "username")) and \
                not (out["security"] != old.get("security") or (old.get("verify") and not out["verify"]))
            if not same:
                raise AppError("mail_password_again")
            out["password"] = old["password"]
        if not out["password"]:
            raise AppError("mail_password_missing")
        if out["security"] == "none":
            raise AppError("mail_password_plain")
    else:
        out["password"] = ""
    return out


def load(db: Any) -> dict[str, Any] | None:
    raw = db.get_internal(KEY)
    return {**DEFAULTS, **raw} if isinstance(raw, dict) and raw.get("host") else None


def view(db: Any) -> dict[str, Any]:
    conf, state = load(db), db.get_internal(STATE) or {}
    shown = {k: v for k, v in (conf or DEFAULTS).items() if k != "password"}
    return {**shown, "configured": bool(conf), "password_set": bool(conf and conf["password"]),
            "last_sent": state.get("sent", 0), "error": state.get("error", ""), "error_at": state.get("error_at", 0)}


# --- sending ------------------------------------------------------------------------------------------

def send(conf: dict[str, Any], subject: str, text: str, page: str = "") -> None:
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = conf["sender"], ", ".join(conf["recipients"]), " ".join(subject.split())[:200]
    msg["Date"], msg["Message-ID"] = formatdate(localtime=True), make_msgid(domain=conf["sender"].rsplit("@", 1)[-1])
    msg["Auto-Submitted"] = "auto-generated"            # so that a ticket system does not answer in circles
    msg.set_content(text)
    if page:
        msg.add_alternative(page, subtype="html")
    context = ssl.create_default_context()
    if not conf["verify"]:
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    try:
        if conf["security"] == "tls":
            server: smtplib.SMTP = smtplib.SMTP_SSL(conf["host"], conf["port"], timeout=20, context=context)
        else:
            server = smtplib.SMTP(conf["host"], conf["port"], timeout=20)
        with server:
            if conf["security"] == "starttls":
                server.starttls(context=context)
            if conf["username"]:
                server.login(conf["username"], conf["password"])
            refused = server.send_message(msg, conf["sender"], conf["recipients"])
        if refused:
            raise AppError("mail_refused", detail=", ".join(refused)[:200])
    except ssl.SSLCertVerificationError as exc:
        raise AppError("mail_untrusted", detail=str(exc.verify_message)[:200]) from exc
    except smtplib.SMTPAuthenticationError as exc:
        raise AppError("mail_login") from exc
    except (smtplib.SMTPNotSupportedError, ssl.SSLError) as exc:
        raise AppError("mail_tls", detail=str(exc)[:200]) from exc
    except (smtplib.SMTPRecipientsRefused, smtplib.SMTPSenderRefused, smtplib.SMTPDataError) as exc:
        raise AppError("mail_refused", detail=" ".join(str(exc).split())[:200]) from exc
    except (OSError, smtplib.SMTPException, UnicodeError) as exc:
        raise AppError("mail_unreachable", detail=" ".join(str(exc).split())[:200]) from exc


# --- contents -----------------------------------------------------------------------------------------

def number(n: int, de: bool) -> str:
    text = f"{n:,}"
    return text.replace(",", ".") if de else text


def _is_waste(m: dict[str, Any]) -> bool:
    return "waste" in m.get("type", "")


def supply_text(m: dict[str, Any], de: bool) -> str:
    level = f"{m['level']} %" if m["level"] >= 0 else ("vorhanden" if de else "some left") if m["level"] == -3 else "?"
    if isinstance(m.get("pages"), int):
        level += (f", etwa {number(m['pages'], de)} Seiten" if de else f", about {number(m['pages'], de)} pages")
    return f"{m['name']}: {level}"


def fault_texts(dev: dict[str, Any], de: bool) -> dict[str, str]:
    """{reason: text} of what the printer itself complains about now."""
    out = {}
    for r in dev.get("reasons") or []:
        base = re.sub(r"-(report|warning|error)$", "", r)
        for word, en, german in FAULTS:
            if base == word:
                out[word] = german if de else en
        if r.endswith("-error") and base not in out:
            out[base] = base
    return out


def condition(p: dict[str, Any], de: bool) -> str:
    dev = p.get("device") or {}
    if dev.get("reachable") is False:
        return "nicht erreichbar" if de else "not reachable"
    if not dev:
        return "noch nicht abgefragt" if de else "not asked yet"
    faults = list(fault_texts(dev, de).values())
    return ", ".join(faults) if faults else ("in Ordnung" if de else "all right")


def report(printers: list[dict[str, Any]], conf: dict[str, Any], address: str = "") -> tuple[str, str, str]:
    """(subject, text, HTML)"""
    de = conf["lang"] == "de"

    def low(m: dict[str, Any]) -> bool:
        return not _is_waste(m) and 0 <= m["level"] <= conf["threshold"]
    printers = sorted(printers, key=lambda p: p["display"].lower())
    n_low = sum(any(low(m) for m in (p.get("device") or {}).get("markers") or []) for p in printers)
    n_bad = sum(condition(p, de) not in ("in Ordnung", "all right") for p in printers)
    day = datetime.now().strftime("%d.%m.%Y" if de else "%Y-%m-%d")
    subject = f"[Spool Center] Druckerbericht vom {day}" if de else f"[Spool Center] Printer report, {day}"
    head = (f"{len(printers)} Drucker, {n_low} mit wenig Material, {n_bad} mit Auffälligkeiten" if de else
            f"{len(printers)} printers, {n_low} low on supplies, {n_bad} with something to look at")
    lines, rows = [head, ""], []
    for p in printers:
        dev = p.get("device") or {}
        facts = [condition(p, de)]
        if isinstance(dev.get("pages"), int):
            facts.append(f"{number(dev['pages'], de)} Seiten insgesamt" if de else f"{number(dev['pages'], de)} pages in total")
        if p.get("lately"):
            n, d = number(p["lately"]["pages"], de), p["lately"]["days"]
            facts.append((f"{n} in den letzten {d} Tagen" if d > 1 else f"{n} seit gestern") if de else
                         (f"{n} in the last {d} days" if d > 1 else f"{n} since yesterday"))
        if dev.get("serial"):
            facts.append((f"Seriennummer {dev['serial']}" if de else f"serial number {dev['serial']}"))
        title = " – ".join(x for x in (p["display"], p.get("location")) if x)
        lines.append(title + (f" ({p['model']})" if p.get("model") else ""))
        lines += ["  " + f for f in facts]
        cells = []
        for m in dev.get("markers") or []:
            mark = "  ! " if low(m) else "  "
            lines.append(mark + supply_text(m, de))
            t = html.escape(supply_text(m, de))
            cells.append(f"<b style=\"color:#b3261e\">{t}</b>" if low(m) else t)
        lines.append("")
        rows.append("<tr><td style=\"padding:8px 14px 8px 0;border-top:1px solid #ddd;vertical-align:top\"><b>" + html.escape(title) +
                    "</b><br><span style=\"color:#666\">" + html.escape(p.get("model") or "") + "</span></td>"
                    "<td style=\"padding:8px 14px 8px 0;border-top:1px solid #ddd;vertical-align:top\">" + "<br>".join(map(html.escape, facts)) + "</td>"
                    "<td style=\"padding:8px 0;border-top:1px solid #ddd;vertical-align:top\">" + "<br>".join(cells) + "</td></tr>")
    if address:
        lines.append(address)
    link = f"<p><a href=\"{html.escape(address)}\">{html.escape(address)}</a></p>" if address else ""
    page = ("<!DOCTYPE html><html><body style=\"font:14px/1.5 sans-serif;color:#222\"><p>" + html.escape(head) +
            "</p><table style=\"border-collapse:collapse;font-size:14px\">" + "".join(rows) + "</table>" + link + "</body></html>")
    return subject, "\n".join(lines).rstrip() + "\n", page


# --- when to send -------------------------------------------------------------------------------------

def slot(conf: dict[str, Any], now: datetime) -> datetime | None:
    """The last time a report was due, up to now."""
    if conf["report"] == "off":
        return None
    at = now.replace(hour=conf["hour"], minute=0, second=0, microsecond=0)
    if at > now:
        at -= timedelta(days=1)
    if conf["report"] == "weekly":
        at -= timedelta(days=(at.weekday() - conf["weekday"]) % 7)
    elif conf["report"] == "monthly":
        at = at.replace(day=1)
    return at


def news(printers: list[dict[str, Any]], conf: dict[str, Any], warned: dict[str, list[str]],
         waiting: dict[str, dict[str, float]]) -> tuple[dict[str, dict[str, str]], dict[str, list[str]]]:
    """({printer: {key: text}} to tell now, what still holds of what was told). waiting: faults seen once; only one that
    is still there at the next query is told (a tray opened for a moment is no fault)."""
    de = conf["lang"] == "de"
    tell: dict[str, dict[str, str]] = {}
    still: dict[str, list[str]] = {}
    for p in printers:
        name, dev = p["name"], p.get("device") or {}
        had = warned.get(name) or []
        if not dev.get("reachable"):
            still[name] = had                                    # switched off: nothing is known, nothing changes
            continue
        present: dict[str, str] = {}
        if conf["supplies"]:
            for m in dev.get("markers") or []:
                key = "supply:" + m["name"]
                limit = conf["threshold"] + (5 if key in had else 0)       # no mail each time the level swings
                if not _is_waste(m) and 0 <= m["level"] <= limit:
                    present[key] = supply_text(m, de)
        if conf["faults"]:
            seen, asked = waiting.setdefault(name, {}), float(dev.get("updated") or 0)
            faults = {"fault:" + k: v for k, v in fault_texts(dev, de).items()}
            for key in list(seen):
                if key not in faults:
                    del seen[key]
            for key, text in faults.items():
                first = seen.setdefault(key, asked)
                if key in had or asked > first:
                    present[key] = text
        still[name] = [k for k in had if k in present]
        fresh = {k: v for k, v in present.items() if k not in had}
        if fresh:
            tell[name] = fresh
    return tell, {k: v for k, v in still.items() if v}


def warning(found: list[tuple[dict[str, Any], dict[str, str]]], conf: dict[str, Any], address: str = "") -> tuple[str, str]:
    """(subject, text) for one or several printers"""
    de = conf["lang"] == "de"
    if len(found) == 1:
        p, items = found[0]
        subject = f"[Spool Center] {p['display']}: {', '.join(items.values())}"
    else:
        subject = f"[Spool Center] Meldungen von {len(found)} Druckern" if de else f"[Spool Center] Messages from {len(found)} printers"
    lines = []
    for p, items in found:
        lines += [p["display"], *("  " + x for x in items.values())]
        for label, value in (("Standort" if de else "Location", p.get("location")), ("Modell" if de else "Model", p.get("model")),
                             ("Seriennummer" if de else "Serial number", (p.get("device") or {}).get("serial"))):
            if value:
                lines.append(f"  {label}: {value}")
        lines.append("")
    if address:
        lines.append(address)
    return subject, "\n".join(lines).rstrip() + "\n"


class Mailer:
    def __init__(self, db: Any, printers: Any, active: Any, address: Any):
        """printers(): the overview with device data; active(): this server is the one in charge; address(): link or ''."""
        self.db, self.printers, self.active, self.address = db, printers, active, address
        self._waiting: dict[str, dict[str, float]] = {}
        self._retry = 0.0
        self._lock = threading.Lock()

    def start(self, conf: dict[str, Any]) -> None:
        """New settings: the next report is the next one due, not the one that would have been due before."""
        with self._lock:
            state = self.db.get_internal(STATE) or {}
            due = slot(conf, datetime.now())
            self.db.set_internal(STATE, {**state, "slot": due.isoformat() if due else "", "error": "", "error_at": 0})
            self._retry = 0.0

    def report_now(self, conf: dict[str, Any]) -> None:
        subject, text, page = report(self.printers(), conf, self.address())
        send(conf, subject, text, page)
        with self._lock:
            state = self.db.get_internal(STATE) or {}
            self.db.set_internal(STATE, {**state, "sent": int(time.time()), "error": "", "error_at": 0})

    def tick(self) -> None:
        conf = load(self.db)
        if not conf or time.monotonic() < self._retry or not self.active():
            return
        with self._lock:
            state = dict(self.db.get_internal(STATE) or {})
            try:
                self._work(conf, state)
            except AppError as exc:
                if not state.get("error"):
                    log.warning("E-mail not sent (%s)", exc.key)   # the reason is shown in the settings; it may name people
                state.update(error=exc.text(conf["lang"]), error_at=int(time.time()))
                self.db.set_internal(STATE, state)
                self._retry = time.monotonic() + RETRY

    def _work(self, conf: dict[str, Any], state: dict[str, Any]) -> None:
        printers = None

        def done(**changes: Any) -> None:
            state.update(changes, sent=int(time.time()), error="", error_at=0)
            self.db.set_internal(STATE, state)
        due = slot(conf, datetime.now())
        if due and due.isoformat() > str(state.get("slot") or ""):
            if (datetime.now() - due).total_seconds() > LATE:
                state["slot"] = due.isoformat()
                self.db.set_internal(STATE, state)
            else:
                printers = self.printers()
                send(conf, *report(printers, conf, self.address()))
                done(slot=due.isoformat())
                log.info("Printer report sent to %d recipient(s)", len(conf["recipients"]))
        if not conf["supplies"] and not conf["faults"]:
            return
        printers = printers if printers is not None else self.printers()
        before = state.get("warned") or {}
        tell, still = news(printers, conf, before, self._waiting)
        if still != before:
            state["warned"] = still
            self.db.set_internal(STATE, state)
        found = [(p, tell[p["name"]]) for p in printers if p["name"] in tell]
        for group in ([found] if len(found) > SINGLE else [[f] for f in found]):
            send(conf, *warning(group, conf, self.address()))
            told = dict(state.get("warned") or {})
            for p, items in group:
                told[p["name"]] = [*told.get(p["name"], []), *items]
            done(warned=told)
            log.info("Message about %s sent to %d recipient(s)", ", ".join(p["name"] for p, _ in group), len(conf["recipients"]))

    def run(self, stop: threading.Event) -> None:
        stop.wait(90)             # after a start: first let the printers be asked
        while not stop.is_set():
            try:
                self.tick()
            except Exception:     # the background worker must never die
                log.exception("Sending e-mails failed")
            stop.wait(60)
