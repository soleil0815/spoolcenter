"""Fetching the certificate of the domain controllers (Settings → Active Directory → Fetch).

Local TLS servers play domain controllers: one presents its chain with the root, one only its own
certificate with the issuer address (AIA) of a local web server, one speaks StartTLS, one has a
certificate that cannot be checked at all."""

import http.server
import os
import socket
import ssl
import subprocess
import tempfile
import threading
import unittest

from app import addir
from app.i18n import AppError


def _run(*args: str) -> None:
    subprocess.run(args, check=True, capture_output=True)


class _Pki:
    def __init__(self, folder: str, aia: str = ""):
        self.d = folder
        p = lambda n: os.path.join(folder, n)      # noqa: E731
        _run("openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
             "-keyout", p("ca.key"), "-out", p("ca.pem"), "-days", "30", "-subj", "/CN=Firma Root CA",
             "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign")
        _run("openssl", "req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
             "-keyout", p("dc.key"), "-out", p("dc.csr"), "-subj", "/CN=dc1.firma.local")
        ext = ("basicConstraints=CA:FALSE\nkeyUsage=digitalSignature\nextendedKeyUsage=serverAuth\n"
               "subjectAltName=DNS:dc1.firma.local,DNS:localhost\nauthorityKeyIdentifier=keyid\n"
               "subjectKeyIdentifier=hash\n")
        if aia:
            ext += f"authorityInfoAccess=caIssuers;URI:{aia}\n"
        with open(p("ext.cnf"), "w") as f:
            f.write(ext)
        _run("openssl", "x509", "-req", "-in", p("dc.csr"), "-CA", p("ca.pem"), "-CAkey", p("ca.key"),
             "-CAcreateserial", "-out", p("dc.pem"), "-days", "20", "-extfile", p("ext.cnf"))
        with open(p("ca.pem")) as f:
            self.ca = f.read()
        with open(p("dc.pem")) as f:
            self.dc = f.read()
        with open(p("chain.pem"), "w") as f:
            f.write(self.dc + self.ca)


class _Dc:
    """A TLS server on 127.0.0.1; with starttls it first answers the LDAP StartTLS request."""

    def __init__(self, cert: str, key: str, starttls: bool = False, refuse: bool = False):
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(cert, key)
        self.starttls, self.refuse = starttls, refuse
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            try:
                conn.settimeout(5)
                if self.starttls:
                    conn.recv(100)
                    code = b"\x35" if self.refuse else b"\x00"     # unavailable / success
                    conn.sendall(b"\x30\x0c\x02\x01\x01\x78\x07\x0a\x01" + code + b"\x04\x00\x04\x00")
                    if self.refuse:
                        conn.close()
                        continue
                with self.ctx.wrap_socket(conn, server_side=True) as t:
                    t.recv(1)
            except (OSError, ssl.SSLError):
                pass

    def close(self) -> None:
        self.sock.close()


class FetchCa(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        base = cls.tmp.name
        # web server for the issuer address (AIA)
        cls.web_dir = os.path.join(base, "web")
        os.makedirs(cls.web_dir)
        handler = lambda *a, **k: http.server.SimpleHTTPRequestHandler(*a, directory=cls.web_dir, **k)  # noqa: E731
        http.server.SimpleHTTPRequestHandler.log_message = lambda *a: None
        cls.web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=cls.web.serve_forever, daemon=True).start()
        aia = f"http://127.0.0.1:{cls.web.server_address[1]}/root.crt"

        os.makedirs(os.path.join(base, "a"))
        cls.pki = _Pki(os.path.join(base, "a"), aia=aia)
        _run("openssl", "x509", "-in", os.path.join(base, "a", "ca.pem"), "-outform", "DER",
             "-out", os.path.join(cls.web_dir, "root.crt"))
        a = lambda n: os.path.join(base, "a", n)     # noqa: E731
        cls.with_root = _Dc(a("chain.pem"), a("dc.key"))
        cls.leaf_only = _Dc(a("dc.pem"), a("dc.key"))
        cls.starttls = _Dc(a("chain.pem"), a("dc.key"), starttls=True)
        cls.refusing = _Dc(a("chain.pem"), a("dc.key"), starttls=True, refuse=True)
        # a second, unrelated certificate authority
        os.makedirs(os.path.join(base, "b"))
        cls.other = _Pki(os.path.join(base, "b"))
        cls.other_dc = _Dc(os.path.join(base, "b", "chain.pem"), os.path.join(base, "b", "dc.key"))

    @classmethod
    def tearDownClass(cls) -> None:
        for s in (cls.with_root, cls.leaf_only, cls.starttls, cls.refusing, cls.other_dc):
            s.close()
        cls.web.shutdown()
        cls.tmp.cleanup()

    def fetch(self, *servers: "_Dc", mode: str = "ldaps") -> dict:
        return addir.fetch_ca({"hosts": " ".join(f"localhost:{s.port}" for s in servers), "mode": mode})

    def test_root_from_the_handshake(self) -> None:
        r = self.fetch(self.with_root)
        self.assertEqual(r["kind"], "root")
        self.assertEqual(r["pem"].strip(), self.pki.ca.strip())
        self.assertEqual(len(r["certs"]), 1)
        self.assertIn("Firma Root CA", r["certs"][0]["subject"])
        self.assertRegex(r["certs"][0]["sha256"], r"^([0-9A-F]{2}:){31}[0-9A-F]{2}$")
        self.assertRegex(r["certs"][0]["sha1"], r"^([0-9A-F]{2}:){19}[0-9A-F]{2}$")
        self.assertTrue(r["servers"][0]["name_ok"])
        ssl.create_default_context(cadata=r["pem"])     # can be stored as it is

    def test_root_over_the_issuer_address(self) -> None:
        r = self.fetch(self.leaf_only)
        self.assertEqual(r["kind"], "root")
        self.assertEqual(r["pem"].strip(), self.pki.ca.strip())

    def test_starttls(self) -> None:
        r = self.fetch(self.starttls, mode="starttls")
        self.assertEqual(r["kind"], "root")

    def test_starttls_refused(self) -> None:
        with self.assertRaises(AppError) as cm:
            self.fetch(self.refusing, mode="starttls")
        self.assertEqual(cm.exception.key, "ad_starttls_refused")

    def test_two_cas_give_the_server_certificates(self) -> None:
        r = self.fetch(self.with_root, self.other_dc)
        self.assertEqual(r["kind"], "server")
        self.assertEqual(r["pem"].count("BEGIN CERTIFICATE"), 2)

    def test_unreachable_is_listed(self) -> None:
        free = socket.socket()
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
        free.close()
        r = addir.fetch_ca({"hosts": f"localhost:{self.with_root.port} localhost:{port}", "mode": "ldaps"})
        self.assertEqual(r["unreachable"], [f"localhost:{port}"])
        with self.assertRaises(AppError) as cm:
            addir.fetch_ca({"hosts": f"localhost:{port}", "mode": "ldaps"})
        self.assertEqual(cm.exception.key, "ad_unreachable")

    def test_name_mismatch_is_reported(self) -> None:
        r = addir.fetch_ca({"hosts": f"127.0.0.1:{self.with_root.port}", "mode": "ldaps"})
        self.assertFalse(r["servers"][0]["name_ok"])

    def test_kerberos_and_bad_hosts(self) -> None:
        with self.assertRaises(AppError) as cm:
            addir.fetch_ca({"hosts": "dc1.firma.local", "mode": "kerberos"})
        self.assertEqual(cm.exception.key, "ad_ca_kerberos")
        with self.assertRaises(AppError) as cm:
            addir.fetch_ca({"hosts": "dc1;rm -rf", "mode": "ldaps"})
        self.assertEqual(cm.exception.key, "ad_hosts_invalid")

    def test_issuer_address_only_http(self) -> None:
        self.assertIsNone(addir._AIA_RE.search("CA Issuers - URI:ldap:///CN=x"))
        self.assertIsNone(addir._AIA_RE.search("CA Issuers - URI:file:///etc/passwd"))

    def test_name_ok(self) -> None:
        self.assertTrue(addir._name_ok("dc1.firma.local", ["*.firma.local"], ""))
        self.assertFalse(addir._name_ok("x.dc1.firma.local", ["*.firma.local"], ""))
        self.assertTrue(addir._name_ok("dc1.firma.local", [], "CN=DC1.firma.local,O=Samba"))


if __name__ == "__main__":
    unittest.main()
