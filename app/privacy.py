"""The data protection sheet: an entry for the record of processing activities (Art. 30(1) GDPR).

Everything Spool Center knows about itself – what is stored for how long, who can sign in, what is encrypted – is
filled in from the present settings. The rest (controller, contacts …) is typed in once. An own text wins over the
automatic one. For every automatic text a digest is kept of what the person last saw when saving, so that the sheet
says which entries have changed since then.
"""

from __future__ import annotations

import hashlib
import os
import re
import time
from typing import Any
from urllib.parse import urlsplit

KEY = "privacy"                 # internal value: {"values": {key: text}, "seen": {key: digest}, "updated": time}
MAX_TEXT = 4000
_DIGEST = re.compile(r"[0-9a-f]{16}", re.ASCII)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u2028\u2029]")

SECTIONS = [("who", "Responsible", "Verantwortliche"),
            ("what", "Processing activity", "Verarbeitungstätigkeit"),
            ("data", "Data, recipients and deletion", "Daten, Empfänger und Löschung"),
            ("security", "Security and remarks", "Sicherheit und Bemerkungen")]

# key, section, needed (an empty one is an open point), label en/de, hint en/de
FIELDS: list[tuple[str, str, bool, tuple[str, str], tuple[str, str]]] = [
    ("controller", "who", True, ("Controller", "Verantwortlicher"),
     ("Name of the organisation, address, phone, e-mail. If several are jointly responsible, name all of them.",
      "Name der Einrichtung, Anschrift, Telefon, E-Mail. Sind mehrere gemeinsam verantwortlich, alle nennen.")),
    ("representative", "who", False, ("Management or representative", "Leitung oder Vertretung"),
     ("Who represents the organisation?", "Wer vertritt die Einrichtung?")),
    ("dpo", "who", True, ("Data protection officer", "Datenschutzbeauftragte Person"),
     ("Name and contact details. If there is none, write \"not appointed\".",
      "Name und Kontaktdaten. Gibt es keine, „nicht benannt“ eintragen.")),
    ("contact", "who", True, ("Department and contact for this processing", "Fachabteilung und Ansprechpartner"),
     ("Who looks after the print server? Name, phone, e-mail.", "Wer betreut den Druckserver? Name, Telefon, E-Mail.")),
    ("activity", "what", True, ("Name", "Bezeichnung"), ("", "")),
    ("introduced", "what", False, ("Introduced on", "Eingeführt am"), ("", "")),
    ("purpose", "what", True, ("Purposes", "Zwecke der Verarbeitung"), ("", "")),
    ("legal", "what", True, ("Legal basis", "Rechtsgrundlage"),
     ("Only a suggestion: the data protection officer decides which one applies to you.",
      "Nur ein Vorschlag: Welche bei euch gilt, entscheidet die datenschutzbeauftragte Person.")),
    ("subjects", "data", True, ("Categories of data subjects", "Kategorien betroffener Personen"), ("", "")),
    ("categories", "data", True, ("Categories of personal data", "Kategorien personenbezogener Daten"), ("", "")),
    ("special", "data", True, ("Special categories (Art. 9 GDPR)", "Besondere Kategorien (Art. 9 DSGVO)"), ("", "")),
    ("internal", "data", True, ("Recipients inside the organisation", "Empfänger intern"), ("", "")),
    ("external", "data", True, ("Recipients outside, processors", "Empfänger extern, Auftragsverarbeiter"),
     ("For example an IT service provider or the company that maintains the printers. If there is none, write \"none\".",
      "Zum Beispiel ein IT-Dienstleister oder die Firma, die die Drucker wartet. Gibt es keine, „keine“ eintragen.")),
    ("transfer", "data", True, ("Transfer to third countries", "Übermittlung in Drittländer"), ("", "")),
    ("retention", "data", True, ("Time limits for deletion", "Löschfristen"), ("", "")),
    ("measures", "security", True, ("Technical measures of the print server", "Technische Maßnahmen des Druckservers"), ("", "")),
    ("organisation", "security", True, ("Further measures on site", "Weitere Maßnahmen vor Ort"),
     ("What Spool Center cannot know: who gets into the server room and onto the server, encrypted disks, how long Docker "
      "or Podman keeps the container log, where the printers stand, what happens to their memory when they are given away.",
      "Was Spool Center nicht wissen kann: wer in den Serverraum und auf den Server kommt, verschlüsselte Festplatten, wie "
      "lange Docker oder Podman das Container-Protokoll aufhebt, wo die Drucker stehen, was bei Rückgabe mit ihrem "
      "Speicher passiert.")),
    ("remarks", "security", False, ("Remarks", "Bemerkungen"),
     ("For example the result of a data protection impact assessment, or the participation of the works council: the log "
      "shows who printed how much.",
      "Zum Beispiel das Ergebnis einer Datenschutz-Folgenabschätzung oder die Beteiligung von Betriebs- oder Personalrat: "
      "Das Protokoll zeigt, wer wie viel gedruckt hat.")),
]
KEYS = [f[0] for f in FIELDS]

_UNITS = {"s": ("second", "seconds", "Sekunde", "Sekunden"), "m": ("minute", "minutes", "Minute", "Minuten"),
          "h": ("hour", "hours", "Stunde", "Stunden"), "d": ("day", "days", "Tag", "Tage"),
          "w": ("week", "weeks", "Woche", "Wochen")}


# --- what this server knows ---------------------------------------------------------------------------

def history(value: str) -> tuple[int, str] | None:
    """JOB_HISTORY as CUPS reads it: (number, unit); (0, "d"): nothing is kept; None: no time limit."""
    value = value.strip() or "30d"
    if value == "Yes":
        return None
    m = re.fullmatch(r"(\d{1,6})([smhdw]?)", value, re.ASCII)
    return (int(m[1]), m[2] or "s") if m and int(m[1]) else (0, "d")


def _host(url: str) -> str:
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def facts(m: Any) -> dict[str, Any]:
    """m: the application module (app.main)."""
    st, ad, oidc = m.DB.get_settings(), m.ad_conf(), m.AUTH.oidc_conf() or {}
    # A printer at the server's USB port has no way through the network that could be encrypted
    ways = [str(p["device_uri"]).split(":", 1)[0].lower() for p in m.CUPS.printers() if not p["is_class"]]
    ways = [w for w in ways if w != "usb"]
    allow = os.environ.get("ALLOW_FROM", "").replace(",", " ").split()
    return {
        "history": history(os.environ.get("JOB_HISTORY", "")),
        "log_details": os.environ.get("CUPS_LOGLEVEL", "").strip() in ("info", "debug", "debug2"),
        "allow": [] if not allow or "all" in [a.lower() for a in allow] else allow,
        "hidden": bool(st.get("hide_job_names")), "encrypted_only": bool(m.encrypted_only()),
        "https": bool(m.CFG.web_https), "own_certificate": bool(m.tls.CERTS and m.tls.CERTS.own),
        "idle_hours": m.CFG.session_idle_hours,
        "ad_group": ad.admin_group if ad.login_enabled else "",
        "oidc_host": _host(str(oidc.get("issuer") or "")), "oidc_group": str(oidc.get("admin_group") or ""),
        "tokens": len(m.AUTH.tokens()),
        "printers": len(ways), "printers_encrypted": sum(w in ("ipps", "https") for w in ways),
        "backup": bool(m.SAVER.enabled), "redundancy": bool(m.CLUSTER.get().configured),
        "updates": bool(m.UPDATES.possible), "mails": len((m.mailer.load(m.DB) or {}).get("recipients") or []),
    }


# --- the automatic texts ------------------------------------------------------------------------------

def _span(h: tuple[int, str], de: bool) -> str:
    n, unit = h
    return f"{n} {_UNITS[unit][(2 if de else 0) + (n != 1)]}"


def _list(items: list[str | None]) -> str:
    return "\n".join(f"• {i}" for i in items if i)


def auto(f: dict[str, Any], lang: str) -> dict[str, str]:
    de = lang == "de"

    def t(en: str, german: str) -> str:
        return german if de else en

    h = f["history"]
    kept = h is None or h[0] > 0
    signin = [t("the local administrator account", "das lokale Administratorkonto"),
              f["ad_group"] and t(f"members of the Active Directory group {f['ad_group']}",
                                  f"Mitglieder der Active-Directory-Gruppe {f['ad_group']}"),
              f["oidc_host"] and t(f"sign-in through {f['oidc_host']} (OpenID Connect)",
                                   f"Anmeldung über {f['oidc_host']} (OpenID Connect)")
              + (t(f", group {f['oidc_group']}", f", Gruppe {f['oidc_group']}") if f["oidc_group"] else "")]
    who = ", ".join(s for s in signin if s)
    n, enc = f["printers"], f["printers_encrypted"]

    return {
        "activity": t("Printing in the network (print server Spool Center)", "Drucken im Netzwerk (Druckserver Spool Center)"),
        "purpose": _list([
            t("Accepting print jobs and passing them on to the network printers",
              "Annehmen von Druckaufträgen und Weitergabe an die Netzwerkdrucker"),
            t("Finding and fixing faults, following up print jobs", "Erkennen und Beheben von Störungen, Nachvollziehen von Druckaufträgen"),
            t("Administration of the printers and protection of the administration against misuse",
              "Verwaltung der Drucker und Schutz der Verwaltung vor Missbrauch")]),
        "legal": t("Art. 6(1)(f) GDPR: legitimate interest in working and secure printing. Public authorities: Art. 6(1)(e) GDPR "
                   "together with the national law that applies to them.",
                   "Art. 6 Abs. 1 Buchst. f DSGVO: berechtigtes Interesse an einem funktionierenden und sicheren Druckbetrieb. "
                   "Öffentliche Stellen: Art. 6 Abs. 1 Buchst. e DSGVO in Verbindung mit dem für sie geltenden Bundes- oder "
                   "Landesrecht."),
        "subjects": _list([
            t("Employees and other persons who print through this server", "Beschäftigte und andere Personen, die über diesen Server drucken"),
            t("Persons named in the printed documents", "Personen, die in den gedruckten Dokumenten vorkommen"),
            t("Administrators of the print server", "Administratoren des Druckservers")]),
        "categories": _list([
            t("Print jobs: user name, name and address of the computer, printer, time, number of pages and sheets, status, document name",
              "Druckaufträge: Benutzername, Name und Adresse des Rechners, Drucker, Zeitpunkt, Seiten- und Blattzahl, Status, Dokumentname")
            + (t(" (the document name is stored, but not shown in the web interface)",
                 " (der Dokumentname wird gespeichert, in der Weboberfläche aber nicht angezeigt)") if f["hidden"] else ""),
            t("Contents of the documents, only until the job is finished", "Inhalte der Dokumente, nur bis der Auftrag erledigt ist"),
            t("Administrators: user name, password of the local account as a hash, times of the sign-ins",
              "Administratoren: Benutzername, Passwort des lokalen Kontos als Prüfwert (Hash), Zeiten der Anmeldungen"),
            t("Program log: sign-ins and failed attempts with address, changes with the administrator's user name",
              "Programmprotokoll: Anmeldungen und Fehlversuche mit Adresse, Änderungen mit Benutzername des Administrators"),
            f["log_details"] and t("Container log: details of print jobs, including user names (CUPS_LOGLEVEL is raised)",
                                   "Container-Protokoll: Einzelheiten zu Druckaufträgen, auch Benutzernamen (CUPS_LOGLEVEL ist erhöht)")]),
        "special": t("The data about print jobs contains none. Printed documents can contain such data; they are on the server only until "
                     "the job is finished.",
                     "In den Angaben zu Druckaufträgen keine. Gedruckte Dokumente können solche Daten enthalten; sie liegen nur auf "
                     "dem Server, bis der Auftrag erledigt ist."),
        "internal": _list([
            t(f"Administrators of the print server: {who}", f"Administratoren des Druckservers: {who}"),
            f["tokens"] and t(f"Programs with an API token: {f['tokens']}", f"Programme mit API-Token: {f['tokens']}"),
            t("The printers: they receive the document and, depending on the model, also the user name and document name",
              "Die Drucker: Sie erhalten das Dokument und je nach Modell auch Benutzername und Dokumentname"),
            f["mails"] and t(f"E-mails about the printers to {f['mails']} recipient(s): state, supplies and page counters of the "
                             "printers, no data about print jobs or users",
                             f"E-Mails über die Drucker an {f['mails']} Empfänger: Zustand, Füllstände und Seitenzähler der "
                             "Drucker, keine Angaben zu Druckaufträgen oder Benutzern"),
            f["redundancy"] and t("The second print server (redundancy): receives the configuration, no print jobs and no log",
                                  "Der zweite Druckserver (Redundanz): erhält die Konfiguration, keine Druckaufträge und kein Protokoll")]),
        "transfer": " ".join(x for x in [
            t("The program does not transfer data about print jobs to third countries.",
              "Das Programm übermittelt keine Angaben zu Druckaufträgen in Drittländer."),
            f["updates"] and t("Once a day it asks GitHub (USA) for new versions; GitHub sees the internet address of the "
                               "connection, but no data about persons or print jobs is sent.",
                               "Einmal am Tag fragt es bei GitHub (USA) nach neuen Versionen; dabei sieht GitHub die "
                               "Internetadresse des Anschlusses, Angaben zu Personen oder Druckaufträgen werden nicht gesendet."),
            f["oidc_host"] and t(f"Administrators sign in through {f['oidc_host']}; their sign-in data is processed there.",
                                 f"Administratoren melden sich über {f['oidc_host']} an; ihre Anmeldedaten werden dort verarbeitet.")] if x),
        "retention": _list([
            t("Data about finished print jobs: ", "Angaben zu erledigten Druckaufträgen: ") + (
                t("no time limit, at most the last 5000 jobs", "ohne zeitliche Grenze, höchstens die letzten 5000 Aufträge") if h is None
                else t(f"deleted after {_span(h, de)}, at most the last 5000 jobs",
                       f"Löschung nach {_span(h, de).replace('Tage', 'Tagen')}, höchstens die letzten 5000 Aufträge") if kept
                else t("deleted as soon as the job is finished", "Löschung, sobald der Auftrag erledigt ist")),
            t("Contents of the documents: deleted as soon as the job is printed or cancelled",
              "Inhalte der Dokumente: Löschung, sobald der Auftrag gedruckt oder abgebrochen ist"),
            t("Sign-ins to the web interface (sessions): after about 24 hours at the latest",
              "Anmeldungen an der Weboberfläche (Sitzungen): spätestens nach etwa 24 Stunden"),
            t("Program log: limited by size (about 3 MB), the oldest entries are overwritten",
              "Programmprotokoll: nach Größe begrenzt (etwa 3 MB), die ältesten Einträge werden überschrieben"),
            t("Local administrator account: until it is changed or the server is removed",
              "Lokales Administratorkonto: bis zur Änderung oder bis der Server außer Betrieb geht")]),
        "measures": _list([
            t(f"Administration only after signing in: {who}. Sign-in is locked for a while after several failed attempts. A session "
              f"ends after {_span((f['idle_hours'], 'h'), de)} without activity.",
              f"Verwaltung nur nach Anmeldung: {who}. Nach mehreren Fehlversuchen ist die Anmeldung eine Zeit lang gesperrt. Eine "
              f"Sitzung endet, wenn {_span((f['idle_hours'], 'h'), de)} lang nichts passiert."),
            t("Web interface encrypted (HTTPS), ", "Weboberfläche verschlüsselt (HTTPS), ") + (
                t("with an own certificate", "mit eigenem Zertifikat") if f["own_certificate"]
                else t("with a self-signed certificate", "mit selbst signiertem Zertifikat")) if f["https"]
            else t("Web interface without own encryption, intended behind a reverse proxy that encrypts",
                   "Weboberfläche ohne eigene Verschlüsselung, vorgesehen hinter einem Reverse Proxy, der verschlüsselt"),
            t("From the computer to the server: only encrypted printing is accepted (IPPS)",
              "Vom Rechner zum Server: nur verschlüsseltes Drucken wird angenommen (IPPS)") if f["encrypted_only"]
            else t("From the computer to the server: encrypted printing is possible, but not required",
                   "Vom Rechner zum Server: verschlüsseltes Drucken ist möglich, aber nicht vorgeschrieben"),
            n and t(f"From the server to the printers: {enc} of {n} connections encrypted",
                    f"Vom Server zu den Druckern: {enc} von {n} Verbindungen verschlüsselt"),
            t("Printing is allowed from these networks: ", "Drucken ist aus diesen Netzen erlaubt: ") + ", ".join(f["allow"]) if f["allow"]
            else t("Printing is allowed from every network that reaches the server",
                   "Drucken ist aus allen Netzen erlaubt, die den Server erreichen"),
            f["hidden"] and t("Document names are hidden in the web interface", "Dokumentnamen sind in der Weboberfläche ausgeblendet"),
            t("Changes by administrators are recorded", "Änderungen durch Administratoren werden protokolliert"),
            f["backup"] and t("The configuration is backed up automatically, without passwords and without data about print jobs",
                              "Die Konfiguration wird automatisch gesichert, ohne Passwörter und ohne Angaben zu Druckaufträgen"),
            f["redundancy"] and t("A second server takes over if this one fails", "Ein zweiter Server übernimmt, wenn dieser ausfällt"),
            f["updates"] and t("Daily check for new versions and security updates",
                               "Tägliche Prüfung auf neue Versionen und Sicherheitsupdates")]),
    }


def notices(f: dict[str, Any], lang: str) -> list[str]:
    """What a data protection officer is likely to ask about, and where to change it. Not printed."""
    de, out = lang == "de", []

    def add(when: Any, en: str, german: str) -> None:
        if when:
            out.append(german if de else en)

    add(f["history"] is None, "The log keeps print jobs without a time limit. JOB_HISTORY in the .env file sets one, e.g. 30d.",
        "Das Protokoll hebt Druckaufträge ohne zeitliche Grenze auf. Mit JOB_HISTORY in der .env legst du eine fest, z. B. 30d.")
    add(not f["hidden"], "Document names are visible to all administrators. You can hide them under General.",
        "Dokumentnamen sind für alle Administratoren sichtbar. Unter „Allgemein“ kannst du sie ausblenden.")
    add(not f["encrypted_only"], "Computers may also print without encryption. \"Only encrypted printing\" is under General.",
        "Rechner dürfen auch unverschlüsselt drucken. „Nur verschlüsselt drucken“ findest du unter „Allgemein“.")
    rest = f["printers"] - f["printers_encrypted"]
    add(rest, f"The connection from the server to {rest} of {f['printers']} printers is not encrypted, which is common with older "
              "ones. Write under \"Further measures on site\" how this network is protected.",
        f"Die Verbindung vom Server zu {rest} von {f['printers']} Druckern ist nicht verschlüsselt, bei älteren "
        "ist das üblich. Schreib unter „Weitere Maßnahmen vor Ort“, wie dieses Netz geschützt ist.")
    add(f["log_details"], "CUPS_LOGLEVEL is raised, so details of print jobs get into the container log. Set it back to warn when you "
                          "are done looking for a fault.",
        "CUPS_LOGLEVEL ist erhöht, dadurch landen Einzelheiten zu Druckaufträgen im Container-Protokoll. Nach der Fehlersuche "
        "wieder auf warn stellen.")
    add(f["oidc_host"], f"Administrators sign in through {f['oidc_host']}. Check whether the provider is in a third country and add it.",
        f"Administratoren melden sich über {f['oidc_host']} an. Prüfe, ob der Anbieter in einem Drittland sitzt, und ergänze es.")
    return out


# --- what the person has typed in ---------------------------------------------------------------------

def clean(data: Any) -> dict[str, Any]:
    """Stored form of whatever comes from the web interface, a backup or the partner server."""
    data = data if isinstance(data, dict) else {}
    values = data.get("values") if isinstance(data.get("values"), dict) else {}
    seen = data.get("seen") if isinstance(data.get("seen"), dict) else {}
    texts = {k: _CONTROL.sub("", values[k].replace("\r\n", "\n")).strip()[:MAX_TEXT]
             for k in KEYS if isinstance(values.get(k), str)}
    updated = data.get("updated")
    return {"values": {k: v for k, v in texts.items() if v},
            "seen": {k: seen[k] for k in KEYS if isinstance(seen.get(k), str) and _DIGEST.fullmatch(seen[k])},
            "updated": updated if isinstance(updated, int) and 0 <= updated < 1 << 40 else 0}


def load(db: Any) -> dict[str, Any]:
    return clean(db.get_internal(KEY))


def save(db: Any, values: dict[str, str], seen: dict[str, str]) -> None:
    db.set_internal(KEY, clean({"values": values, "seen": seen, "updated": int(time.time())}))


def view(m: Any, lang: str) -> dict[str, Any]:
    f, stored = facts(m), load(m.DB)
    texts = {lg: auto(f, lg) for lg in ("en", "de")}
    i = 1 if lang == "de" else 0
    fields = []
    for key, section, needed, label, hint in FIELDS:
        text = texts[lang].get(key, "")
        # both languages count, so that the digest is the same whoever looks
        digest = hashlib.sha256(f"{texts['en'][key]}\n{texts['de'][key]}".encode()).hexdigest()[:16] if text else ""
        fields.append({"key": key, "section": section, "needed": needed, "label": label[i], "hint": hint[i], "auto": text,
                       "value": stored["values"].get(key, ""), "digest": digest,
                       "changed": bool(digest and stored["updated"] and stored["seen"].get(key) != digest)})
    return {"sections": [{"key": s[0], "title": s[1 + i]} for s in SECTIONS], "fields": fields,
            "updated": stored["updated"], "notices": notices(f, lang), "version": m.config.VERSION}
