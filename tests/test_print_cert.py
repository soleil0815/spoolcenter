"""The certificate for encrypted printing (ipps) stays the same, whatever the name service says.

Runs the functions of docker/entrypoint.sh in a real sh, with stand-ins for hostname, ip and getent.
CUPS chooses NAME.crt/.key by the name of the address a client connected to and makes a new one for an
unknown name; iPhones then ask whether the printer is still the same one.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ENTRYPOINT = Path(__file__).resolve().parent.parent / "docker" / "entrypoint.sh"
pytestmark = pytest.mark.skipif(not shutil.which("openssl"), reason="openssl missing")


def functions() -> str:
    text = ENTRYPOINT.read_text()
    start = text.index('TLS_SYNCED=""')
    return text[start:text.index("# Avahi: the same host name on both servers")]


class Server:
    def __init__(self, root: Path):
        self.root = root
        self.ssl = root / "cups" / "ssl"
        self.tls = root / "app" / "tls"
        self.bin = root / "bin"
        for d in (self.ssl, self.tls, self.bin, root / "run"):
            d.mkdir(parents=True)
        self.tool("hostname", "echo ps")
        self.tool("ip", "echo '2: eth0    inet 192.0.2.10/24 scope global eth0'\n"
                        "echo '2: eth0    inet6 fe80::1/64 scope link'")
        self.dns("ps.firma.local")

    def tool(self, name: str, body: str) -> None:
        f = self.bin / name
        f.write_text(f"#!/bin/sh\n{body}\n")
        f.chmod(0o755)

    def dns(self, v4: str = "", v6: str = "") -> None:
        self.tool("getent", 'case "$2" in\n'
                            + (f'192.0.2.10) echo "$2 {v4}" ;;\n' if v4 else "")
                            + (f'fe80::1) echo "$2 {v6}" ;;\n' if v6 else "")
                            + "*) exit 2 ;;\nesac")

    def make(self, folder: Path, name: str, cn: str = "", days: int = 3650) -> bytes:
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", str(days),
                        "-keyout", str(folder / f"{name}.key"), "-out", str(folder / f"{name}.crt"),
                        "-subj", f"/CN={cn or name}"], check=True, capture_output=True)
        return (folder / f"{name}.crt").read_bytes()

    def own(self, cn: str) -> bytes:
        cert = self.make(self.tls, "server", cn)
        (self.tls / "own").write_text("own\n")
        return cert

    def start(self, then: str = "") -> str:
        """A start of the container: first run, the answer of the name service, the next run."""
        script = (f'set -eu\nDATA="{self.root}"; SERVERROOT="{self.root}/cups"; RUNDIR="{self.root}/run"\n'
                  "say() { echo \"$*\"; }\n" + functions()
                  + "\ncups_tls_sync || true\nwait\ncups_tls_sync || true\n" + then)
        out = subprocess.run(["sh", "-c", script], capture_output=True, text=True, timeout=60,
                             env={**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}"})
        assert out.returncode == 0 and not out.stderr, out.stderr
        return out.stdout

    def served(self) -> set[bytes]:
        for crt in self.ssl.glob("*.crt"):
            key = crt.with_suffix(".key")
            assert key.stat().st_mode & 0o777 == 0o600
            pub = [subprocess.run(cmd, capture_output=True, check=True).stdout for cmd in (
                ["openssl", "x509", "-in", str(crt), "-noout", "-pubkey"],
                ["openssl", "pkey", "-in", str(key), "-pubout"])]
            assert pub[0] == pub[1], crt.name
        return {f.read_bytes() for f in self.ssl.glob("*.crt") if not f.name.startswith(".")}

    def names(self) -> set[str]:
        return {f.stem for f in self.ssl.glob("*.crt") if not f.name.startswith(".")}


@pytest.fixture
def server(tmp_path):
    return Server(tmp_path)


def test_one_certificate_for_every_name_and_every_restart(server):
    server.dns("PS.firma.local", "ps-2.local")
    server.start()
    first = server.served()
    assert len(first) == 1
    assert {"ps", "ps.local", "ps.firma.local", "PS.firma.local", "ps-2.local"} <= server.names()
    server.dns()                      # DNS does not answer
    server.start()
    server.dns("drucker.firma.local")  # a new DNS entry
    server.start()
    assert server.served() == first and "drucker.firma.local" in server.names()


def test_update_keeps_the_certificate_clients_know(server):
    server.make(server.ssl, "ps")
    known = server.make(server.ssl, "ps.firma.local")
    server.start()
    assert server.served() == {known}


def test_update_without_dns_keeps_the_one_of_the_host_name(server):
    server.dns()
    known = server.make(server.ssl, "ps")
    server.start()
    assert server.served() == {known}


def test_certificate_made_by_cups_for_a_new_name_is_replaced(server):
    server.start()
    first = server.served()
    server.make(server.ssl, "fremd.local")
    server.start()
    assert server.served() == first and "fremd.local" in server.names()


def test_own_certificate_for_all_names_and_back(server):
    server.start()
    first = server.served()
    own = server.own("druck.firma.local")
    log = server.start()
    assert server.served() == {own}
    assert re.search(r"own certificate used for .*ps\.firma\.local", log)
    (server.tls / "own").unlink()
    server.start()
    assert server.served() == first


def test_copies_of_an_own_certificate_are_not_taken_for_the_self_signed_one(server):
    own = server.make(server.ssl, "ps.firma.local")
    (server.ssl / ".spoolcenter-names").write_text("ps.firma.local\n")
    server.start()
    assert own not in server.served() and len(server.served()) == 1
    assert not (server.ssl / ".spoolcenter-names").exists()


def test_expiring_or_broken_certificates_are_not_kept(server):
    old = server.make(server.ssl, "ps.firma.local", days=5)
    server.make(server.ssl, "ps")
    (server.ssl / "ps.key").write_text("broken")
    server.start()
    assert len(server.served()) == 1 and old not in server.served()


def test_nothing_is_written_when_nothing_changed(server):
    server.start()
    before = {f.name: f.stat().st_mtime_ns for f in server.ssl.iterdir()}
    server.start("cups_tls_sync\ncups_tls_sync")
    assert before == {f.name: f.stat().st_mtime_ns for f in server.ssl.iterdir()}


def test_the_first_sync_comes_before_cups():
    text = ENTRYPOINT.read_text()
    assert text.index("\ncups_tls_sync || true") < text.index("$DROP cupsd -f")
