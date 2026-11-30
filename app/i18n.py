"""User-facing messages in English and German.

Code raises AppError (or a subclass) with a message key; the HTTP layer
renders it in the language the browser asked for.
"""

from __future__ import annotations

from typing import Any

LANGS = ("en", "de")

MESSAGES: dict[str, tuple[str, str]] = {
    # --- authentication ---
    "login_required": ("Please sign in.", "Bitte anmelden."),
    "csrf": ("Security token missing or expired. Please reload the page.",
             "Sicherheitstoken fehlt oder ist abgelaufen. Bitte Seite neu laden."),
    "foreign_origin": ("Request from a foreign origin rejected.", "Anfrage von fremder Herkunft abgelehnt."),
    "json_required": ("Please send JSON.", "Bitte JSON senden."),
    "too_many_attempts": ("Too many attempts. Please wait {seconds} seconds.",
                          "Zu viele Versuche. Bitte {seconds} Sekunden warten."),
    "bad_login": ("Wrong username or password.", "Benutzername oder Passwort falsch."),
    "setup_done": ("Setup has already been completed.", "Die Einrichtung ist bereits abgeschlossen."),
    "setup_code_wrong": ("The setup code is not correct.", "Der Einrichtungscode stimmt nicht."),
    "username_invalid": ("The username may only contain letters, digits and . _ - @.",
                         "Der Benutzername darf nur Buchstaben, Ziffern und . _ - @ enthalten."),
    "password_short": ("The password must be at least {n} characters long.",
                       "Das Passwort muss mindestens {n} Zeichen haben."),
    "password_long": ("The password is too long.", "Das Passwort ist zu lang."),
    "password_current_wrong": ("The current password is not correct.", "Das aktuelle Passwort stimmt nicht."),
    "password_ad": ("Passwords of AD accounts are changed in Active Directory.",
                    "Das Passwort von AD-Konten wird im Active Directory geändert."),
    # --- CUPS / queues ---
    "cups_unreachable": ("CUPS is not reachable: {detail}", "CUPS ist nicht erreichbar: {detail}"),
    "cups_error": ("CUPS reports error 0x{status:04x} {detail}", "CUPS meldet Fehler 0x{status:04x} {detail}"),
    "tool_timeout": ("{tool} did not answer in time.", "{tool} hat nicht rechtzeitig geantwortet."),
    "tool_missing": ("{tool} is not installed.", "{tool} ist nicht installiert."),
    "tool_failed": ("{tool} failed.", "{tool} ist fehlgeschlagen."),
    "queue_name_invalid": ("The queue name may only contain letters, digits, dot, hyphen and underscore "
                           "(max. 63 characters, no spaces).",
                           "Der Warteschlangenname darf nur Buchstaben, Ziffern, Punkt, Binde- und "
                           "Unterstrich enthalten (max. 63 Zeichen, keine Leerzeichen)."),
    "display_invalid": ("The display name may contain letters, digits, spaces and . ( ) + & - "
                        "(max. 80 characters).",
                        "Der Anzeigename darf Buchstaben, Ziffern, Leerzeichen und . ( ) + & - "
                        "enthalten (max. 80 Zeichen)."),
    "location_invalid": ("The location contains invalid characters.", "Der Standort enthält ungültige Zeichen."),
    "driver_unknown": ("Unknown driver.", "Unbekannter Treiber."),
    "driver_not_found": ("This driver is not installed on the server.",
                         "Dieser Treiber ist auf dem Server nicht installiert."),
    "everywhere_needs_ipp": ("Driverless (IPP Everywhere) only works with an IPP printer.",
                             "Treiberlos (IPP Everywhere) geht nur mit einem IPP-Drucker."),
    "queue_exists": ("A queue with this name already exists.", "Eine Warteschlange mit diesem Namen gibt es schon."),
    "queue_not_found": ("Queue not found.", "Warteschlange nicht gefunden."),
    "queue_missing": ("Queue {name} does not exist.", "Warteschlange {name} gibt es nicht."),
    "value_invalid": ("Invalid value for {key}.", "Ungültiger Wert für {key}."),
    "action_unknown": ("Unknown action.", "Unbekannte Aktion."),
    "job_invalid": ("Invalid job number.", "Ungültige Auftragsnummer."),
    "same_queue": ("Source and target are the same.", "Quelle und Ziel sind gleich."),
    "no_testpage": ("No test page found.", "Keine Testseite gefunden."),
    "ppd_failed": ("The printer does not provide everything needed for driverless printing. "
                   "Please choose “PostScript” or a driver by model.",
                   "Der Drucker liefert nicht alle Angaben für den treiberlosen Betrieb. "
                   "Bitte „PostScript“ oder einen Treiber nach Modell wählen."),
    "printer_unreachable": ("CUPS cannot reach the printer. Is it switched on and reachable on the network?",
                            "CUPS erreicht den Drucker nicht. Ist er eingeschaltet und im Netz erreichbar?"),
    "selection_invalid": ("Invalid selection.", "Ungültige Auswahl."),
    # --- devices ---
    "host_invalid": ("Invalid address. Please enter an IP address or host name.",
                     "Ungültige Adresse. Bitte IP-Adresse oder Hostnamen eingeben."),
    "port_invalid": ("Invalid port.", "Ungültiger Port."),
    "path_invalid": ("Invalid path.", "Ungültiger Pfad."),
    "uri_unsupported": ("Address {uri} is not supported.", "Adresse {uri} wird nicht unterstützt."),
    "probe_failed": ("The printer answers neither via IPP (port 631) nor raw printing (port 9100).{detail}",
                     "Der Drucker antwortet weder per IPP (Port 631) noch per Rohdruck (Port 9100).{detail}"),
    # --- distribution / templates / backup ---
    "pick_printer": ("Please select at least one printer.", "Bitte mindestens einen Drucker auswählen."),
    "default_not_selected": ("The default printer must be one of the selected printers.",
                             "Der Standarddrucker muss zu den ausgewählten gehören."),
    "template_exists": ("A template with this name already exists.", "Eine Vorlage mit diesem Namen gibt es schon."),
    "template_not_found": ("Template not found.", "Vorlage nicht gefunden."),
    "not_a_backup": ("This is not a Spool Center backup.", "Das ist keine Spool-Center-Sicherung."),
    "not_found": ("Not found.", "Nicht gefunden."),
    "forbidden": ("Access denied.", "Zugriff verweigert."),
    "cluster_standby": ("This server is on standby. Please make changes on the active server ({active}) – "
                        "they are copied here automatically.",
                        "Dieser Server ist im Standby. Änderungen bitte am aktiven Server ({active}) vornehmen – "
                        "sie werden automatisch hierher übertragen."),
    "cluster_not_ready": ("Redundancy: this server is not active right now ({state}). Changes are not possible.",
                          "Redundanz: Dieser Server ist gerade nicht aktiv ({state}). Änderungen sind nicht möglich."),
    "restore_exists": ("already exists, skipped", "gibt es schon, übersprungen"),
    "restore_created": ("created", "angelegt"),
    "input_invalid": ("Invalid input: {fields}", "Eingabe ungültig: {fields}"),
}


class AppError(Exception):
    """An error with a translatable message."""

    status = 400

    def __init__(self, key: str, status: int | None = None, raw: str | None = None, **params: Any):
        self.key = key
        self.params = params
        self.raw = raw  # untranslated text, e.g. output of a CUPS tool
        if status is not None:
            self.status = status
        super().__init__(raw or tr(key, "en", **params))

    def text(self, lang: str) -> str:
        return self.raw if self.raw else tr(self.key, lang, **self.params)


def tr(key: str, lang: str, **params: Any) -> str:
    en, de = MESSAGES.get(key, (key, key))
    text = de if lang == "de" else en
    try:
        return text.format(**params)
    except (KeyError, IndexError, ValueError):
        return text


def pick_lang(header_lang: str | None, accept_language: str | None) -> str:
    """X-Lang header from the UI wins, then the browser's Accept-Language."""
    if header_lang in LANGS:
        return header_lang
    for part in (accept_language or "").split(","):
        code = part.split(";")[0].strip().lower()[:2]
        if code in LANGS:
            return code
    return "en"
