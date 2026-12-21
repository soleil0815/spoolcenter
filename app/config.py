"""Settings from environment variables (.env)."""

from __future__ import annotations

import os
from dataclasses import dataclass

# Set by the release workflow at build time (Docker build argument VERSION)
VERSION = os.environ.get("SPOOLCENTER_VERSION", "").strip() or "dev"


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None or v.strip() == "":
        return default
    return v.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int, lo: int, hi: int) -> int:
    try:
        v = int(os.environ.get(name, default))
    except ValueError:
        return default
    return max(lo, min(hi, v))


@dataclass(frozen=True)
class Config:
    data_dir: str
    cups_socket: str
    cups_port: int
    web_port: int
    web_https: bool
    poll_interval: int
    trust_proxy: bool
    session_idle_hours: int
    ldap_url: str
    ldap_domain: str
    ldap_base_dn: str
    ldap_admin_group: str
    ldap_ca_file: str
    ldap_tls_verify: bool
    ldap_starttls: bool
    ldap_kerberos: bool       # ldap:// with Kerberos, signed and sealed (no certificate needed)
    ldap_bind_user: str       # service account: reads OUs and groups for the printer dialog
    ldap_bind_password: str
    paper: str
    source_url: str

    @property
    def paper_media(self) -> str:
        """Default paper for new queues, as IPP media name ("" = driver default)."""
        return {"a4": "iso_a4_210x297mm", "letter": "na_letter_8.5x11in"}.get(self.paper, "")

    @property
    def ldap_enabled(self) -> bool:
        return bool(self.ldap_url and self.ldap_base_dn and self.ldap_admin_group)


def load() -> Config:
    return Config(
        data_dir=os.environ.get("SPOOLCENTER_DATA", "/data/app"),
        cups_socket=os.environ.get("CUPS_SOCKET", "/run/cups/cups.sock"),
        cups_port=_int("CUPS_PORT", 631, 1, 65535),
        web_port=_int("WEB_PORT", 8631, 1, 65535),
        web_https=_bool("WEB_HTTPS", True),
        poll_interval=_int("POLL_INTERVAL", 300, 30, 86400),
        trust_proxy=_bool("TRUST_PROXY", False),
        session_idle_hours=_int("SESSION_IDLE_HOURS", 8, 1, 72),
        ldap_url=os.environ.get("LDAP_URL", "").strip(),
        ldap_domain=os.environ.get("LDAP_DOMAIN", "").strip(),
        ldap_base_dn=os.environ.get("LDAP_BASE_DN", "").strip(),
        ldap_admin_group=os.environ.get("LDAP_ADMIN_GROUP", "").strip(),
        ldap_ca_file=os.environ.get("LDAP_CA_FILE", "").strip(),
        ldap_tls_verify=_bool("LDAP_TLS_VERIFY", True),
        ldap_starttls=_bool("LDAP_STARTTLS", False),
        ldap_kerberos=_bool("LDAP_KERBEROS", False),
        ldap_bind_user=os.environ.get("LDAP_BIND_USER", "").strip(),
        ldap_bind_password=os.environ.get("LDAP_BIND_PASSWORD", ""),
        paper=os.environ.get("PAPER_SIZE", "a4").strip().lower(),
        source_url=_source_url(os.environ.get("SOURCE_URL", "")),
    )


DEFAULT_SOURCE_URL = "https://github.com/soleil0815/spoolcenter"


def _source_url(value: str) -> str:
    """Where users get the source code (AGPL section 13). Only plain http(s) URLs."""
    value = value.strip()
    if value.startswith(("https://", "http://")) and not any(c in value for c in " \"<>'"):
        return value[:300]
    return DEFAULT_SOURCE_URL
