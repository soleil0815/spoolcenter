"""What is new, for the person who has just updated: shown once after signing in, later under "What's new".

Only what an administrator notices or has to do, in both languages; everything else is in CHANGELOG.md.
Newest first; "version" is major.minor of the release that brings it. "todo": what has to be done.
"""

from __future__ import annotations

from typing import Any

NEWS: list[dict[str, Any]] = [
    {"version": "0.24",
     "todo": {"en": [], "de": []},
     "items": {
         "en": ["The overview shows page counter and serial number, and with some printers how many pages are left. For this, "
                "Spool Center asks the printers by SNMP (read only, community public).",
                "Settings → Monitoring: other SNMP communities and SNMP v3, and e-mails about the printers – as a report, or at "
                "once when supplies run low or there is a fault. E-mail is off until you switch it on.",
                "“Toner empty” no longer stays after changing the toner."],
         "de": ["Die Übersicht zeigt Seitenzähler und Seriennummer, bei manchen Druckern auch die Restseiten. Dafür fragt Spool "
                "Center die Drucker per SNMP (nur lesend, Community public).",
                "Einstellungen → Überwachung: andere SNMP-Communitys und SNMP v3, dazu E-Mails über die Drucker – als Bericht oder "
                "sofort, wenn Material knapp wird oder etwas klemmt. E-Mail ist aus, bis du sie einschaltest.",
                "„Toner leer“ bleibt nach dem Tonerwechsel nicht mehr stehen."]}},
    {"version": "0.23",
     "todo": {"en": [], "de": []},
     "items": {
         "en": ["Settings → Data protection: a sheet for the data protection officer (record of processing activities, Art. 30 "
                "GDPR), filled in from your settings. Complete it, then print it or save it as a PDF.",
                "User, computer and document name of print jobs are no longer written to the container log."],
         "de": ["Einstellungen → Datenschutz: ein Blatt für die datenschutzbeauftragte Person (Verzeichnis von "
                "Verarbeitungstätigkeiten, Art. 30 DSGVO), ausgefüllt aus deinen Einstellungen. Ergänzen, dann drucken oder "
                "als PDF speichern.",
                "Benutzer, Rechner und Dokumentname von Druckaufträgen stehen nicht mehr im Container-Protokoll."]}},
    {"version": "0.22",
     "todo": {"en": [], "de": []},
     "items": {
         "en": ["Automatic backup: under Settings → Backup and diagnostics you can have the configuration saved after every "
                "change. It is off until you switch it on.",
                "The present setup can be downloaded as a configuration file, with which a new server sets itself up. For "
                "printers in that file, the address alone is enough now.",
                "Printers that report too little for driverless printing get a driver made from their own answer, also in "
                "other subnets."],
         "de": ["Automatische Sicherung: Unter Einstellungen → Sicherung und Diagnose kannst du die Konfiguration nach jeder "
                "Änderung sichern lassen. Sie ist aus, bis du sie einschaltest.",
                "Die jetzige Einrichtung gibt es als Konfigurationsdatei zum Herunterladen, mit der sich ein neuer Server "
                "selbst einrichtet. Für Drucker reicht in dieser Datei jetzt die Adresse.",
                "Drucker, die für treiberloses Drucken zu wenig melden, bekommen einen Treiber aus ihren eigenen Angaben, "
                "auch in anderen Subnetzen."]}},
    {"version": "0.21",
     "todo": {"en": [], "de": []},
     "items": {
         "en": ["Spool Center now tells you when there is a newer version: at the bottom next to the version number, and under "
                "Settings → General. It looks at GitHub once a day for that; nothing about your server is sent."],
         "de": ["Spool Center sagt jetzt Bescheid, wenn es eine neuere Version gibt: unten neben der Versionsnummer und unter "
                "Einstellungen → Allgemein. Dafür schaut es einmal am Tag bei GitHub nach; über deinen Server wird nichts "
                "übertragen."]}},
    {"version": "0.20",
     "todo": {"en": [], "de": []},
     "items": {
         "en": ["The settings are divided into tabs, and options are no longer hidden behind a fold.",
                "\"Driverless possible\" is now checked with CUPS itself. If a printer does not report enough, a driver by "
                "model is suggested right away."],
         "de": ["Die Einstellungen sind in Reiter aufgeteilt, und Optionen sind nicht mehr zugeklappt.",
                "„Treiberlos möglich“ wird jetzt mit CUPS selbst geprüft. Meldet ein Drucker zu wenig, ist gleich ein "
                "Treiber nach Modell vorgeschlagen."]}},
    {"version": "0.19",
     "todo": {"en": [], "de": []},
     "items": {
         "en": ["Add printer → Search the network: finds printers in your own network and in other subnets, with model "
                "and location. Printers that are already set up are left out.",
                "Older printers without IPP now tell their model by SNMP, so the right driver is suggested."],
         "de": ["Drucker hinzufügen → Im Netzwerk suchen: findet Drucker im eigenen Netz und in anderen Subnetzen, mit "
                "Modell und Standort. Schon eingerichtete Drucker werden ausgelassen.",
                "Ältere Drucker ohne IPP verraten ihr Modell jetzt per SNMP, der passende Treiber wird vorgeschlagen."]}},
    {"version": "0.18",
     "todo": {
         "en": ["If you deploy by Group Policy: download the package under Deployment again and replace "
                "spoolcenter-agent.ps1 on your share. The computers take the new agent over by themselves.",
                "If you use the Mac script with a default printer: create it again under Deployment."],
         "de": ["Bei Verteilung per Gruppenrichtlinie: unter Verteilung das Paket neu herunterladen und "
                "spoolcenter-agent.ps1 in der Freigabe ersetzen. Die Rechner übernehmen den neuen Agenten von selbst.",
                "Mac-Skript mit Standarddrucker: unter Verteilung neu erzeugen."]},
     "items": {
         "en": ["Settings → General: only encrypted printing (IPPS). New installations switch to it as soon as an own "
                "certificate is stored; on this server nothing changes until you switch it on.",
                "The agent no longer loses printers when their address changes, and it sets the default printer again "
                "right away.",
                "On Macs the default printer now counts even if \"Last Printer Used\" was set before.",
                "The printer model is shown for every printer and can be changed under Edit.",
                "iPhones no longer ask again and again whether a printer is still the same one.",
                "For larger environments: sign-in with OpenID Connect, API tokens and setting up from a file."],
         "de": ["Einstellungen → Allgemein: nur verschlüsselt drucken (IPPS). Neue Installationen stellen sich darauf um, "
                "sobald ein eigenes Zertifikat hinterlegt ist; auf diesem Server ändert sich nichts, bis du es einschaltest.",
                "Der Agent verliert keine Drucker mehr, wenn sich ihre Adresse ändert, und setzt den Standarddrucker "
                "gleich wieder.",
                "Am Mac gilt der Standarddrucker jetzt auch, wenn vorher „Zuletzt verwendeter Drucker“ eingestellt war.",
                "Das Druckermodell steht bei jedem Drucker und lässt sich unter Bearbeiten ändern.",
                "iPhones fragen nicht mehr immer wieder, ob ein Drucker noch derselbe ist.",
                "Für größere Umgebungen: Anmeldung mit OpenID Connect, API-Token und Einrichtung aus einer Datei."]}},
]


def _key(version: Any) -> tuple[int, ...]:
    try:
        return tuple(int(x) for x in str(version).split("."))
    except ValueError:
        return ()


def latest() -> str:
    return NEWS[0]["version"]


def view(seen: str | None, lang: str) -> dict[str, Any]:
    """All entries in one language; "unseen": how many to show now. Somebody of whom nothing is known
    has updated from a version before the first entry: everything here is new."""
    n = len(NEWS) if seen is None else sum(1 for e in NEWS if _key(e["version"]) > _key(seen))
    return {"unseen": n, "news": [{"version": e["version"], "todo": e["todo"][lang], "items": e["items"][lang]}
                                  for e in NEWS]}
