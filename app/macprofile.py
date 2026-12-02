"""Configuration profile (.mobileconfig) with AirPrint printers for Mac, iPhone and iPad.

One com.apple.airprint payload lists the chosen queues (address, resource path printers/NAME, port,
TLS). Installed by double-click or distributed by an MDM solution, the devices set the printers up
via AirPrint - on the Mac with the capabilities Spool Center reports (duplex, trays), without the
detour via the generic PostScript driver that macOS picks for some models found by Bonjour.

The profile is unsigned; macOS shows it as "unverified" until an administrator signs it, e.g.
  security cms -S -N "certificate name" -i in.mobileconfig -o signed.mobileconfig
Identifiers are derived from server and title, so a new profile with the same name replaces the old
one on the device instead of being added next to it.
"""

from __future__ import annotations

import plistlib
import re
import unicodedata
import uuid

TEXT = {
    "en": {"display": "{title} (Spool Center)",
           "description": "Printers from Spool Center on {host}: {printers}"},
    "de": {"display": "{title} (Spool Center)",
           "description": "Drucker von Spool Center auf {host}: {printers}"},
}
_NS = uuid.UUID("6f1c3c2e-6c55-4f4e-9f6b-2a1c5e0b7d41")  # fixed namespace: stable UUIDs per identifier


_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"})


def _label(text: str) -> str:
    """A part of a reverse-DNS identifier: letters, digits and hyphens."""
    text = unicodedata.normalize("NFKD", text.translate(_UMLAUTS)).encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^A-Za-z0-9-]+", "-", text).strip("-").lower()[:60] or "printers"


def identifier(host: str, title: str) -> str:
    return f"local.spoolcenter.{_label(host)}.{_label(title)}"


def filename(title: str) -> str:
    return f"spoolcenter-{_label(title)}.mobileconfig"


def build(title: str, host: str, port: int, printers: list[dict[str, str]], tls: bool = False,
          lang: str = "en") -> bytes:
    """printers: [{"queue": CUPS queue name, "name": display name}] - the profile as XML plist."""
    t = TEXT["de" if lang == "de" else "en"]
    title = " ".join(title.split())[:80] or "Printers"
    ident = identifier(host, title)
    entries = []
    for p in printers:
        entry: dict[str, object] = {"IPAddress": host, "ResourcePath": f"printers/{p['queue']}", "Port": int(port)}
        if tls:
            entry["ForceTLS"] = True
        entries.append(entry)
    names = ", ".join(p["name"] for p in printers)
    payload = {
        "PayloadType": "com.apple.airprint",
        "PayloadVersion": 1,
        "PayloadIdentifier": ident + ".airprint",
        "PayloadUUID": str(uuid.uuid5(_NS, ident + ".airprint")).upper(),
        "PayloadDisplayName": "AirPrint",
        "AirPrint": entries,
    }
    profile = {
        "PayloadType": "Configuration",
        "PayloadVersion": 1,
        "PayloadIdentifier": ident,
        "PayloadUUID": str(uuid.uuid5(_NS, ident)).upper(),
        "PayloadDisplayName": t["display"].format(title=title),
        "PayloadDescription": t["description"].format(host=host, printers=names),
        "PayloadOrganization": "Spool Center",
        "PayloadScope": "System",          # macOS: for all users of the Mac; iOS ignores it
        "PayloadRemovalDisallowed": False,
        "PayloadContent": [payload],
    }
    return plistlib.dumps(profile, fmt=plistlib.FMT_XML, sort_keys=True)
