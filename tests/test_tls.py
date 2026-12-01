"""HTTPS: certificates (needs the openssl program) and the redirect on the HTTPS port."""

import base64
import os
import stat
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import tls  # noqa: E402
from app.i18n import AppError  # noqa: E402
from app.serve import _Redirect  # noqa: E402


def ossl(cwd, *args):
    subprocess.run(["openssl", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture(scope="module")
def pki(tmp_path_factory):
    d = tmp_path_factory.mktemp("pki")
    ossl(d, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.crt", "-days", "30",
         "-subj", "/CN=Test CA")
    ossl(d, "req", "-newkey", "rsa:2048", "-nodes", "-keyout", "srv.key", "-out", "srv.csr", "-subj", "/CN=druck.firma.local")
    (d / "ext").write_text("subjectAltName=DNS:druck.firma.local,IP:192.0.2.10\n")
    ossl(d, "x509", "-req", "-in", "srv.csr", "-CA", "ca.crt", "-CAkey", "ca.key", "-CAcreateserial", "-out", "srv.crt",
         "-days", "30", "-extfile", "ext")
    ossl(d, "req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-keyout", "other.key",
         "-out", "other.csr", "-subj", "/CN=x")
    (d / "chain.pem").write_bytes((d / "ca.crt").read_bytes() + (d / "srv.crt").read_bytes())   # leaf not first
    ossl(d, "pkcs12", "-export", "-in", "srv.crt", "-certfile", "ca.crt", "-inkey", "srv.key", "-out", "srv.pfx",
         "-passout", "pass:geheim")
    ossl(d, "pkey", "-in", "srv.key", "-aes256", "-out", "enc.key", "-passout", "pass:geheim")
    ossl(d, "x509", "-in", "srv.crt", "-outform", "DER", "-out", "srv.der")
    return d


def b64(path):
    return base64.b64encode(path.read_bytes()).decode()


def test_self_signed_certificate_is_created_privately_and_kept(tmp_path):
    c = tls.Certificates(str(tmp_path / "tls"))
    c.ensure()
    info = c.info()
    assert info["self_signed"] and not info["own"] and info["names"] and info["expires"] > 0
    assert stat.S_IMODE(os.stat(tmp_path / "tls").st_mode) == 0o700
    assert stat.S_IMODE(os.stat(c.key).st_mode) == 0o600
    before = (tmp_path / "tls" / "server.crt").read_bytes()
    c.ensure()                                             # still valid long enough: kept
    assert (tmp_path / "tls" / "server.crt").read_bytes() == before
    ctx = c.make_context()
    assert ctx.minimum_version >= tls.ssl.TLSVersion.TLSv1_2


def test_own_certificate_pem_der_pfx_and_back(tmp_path, pki):
    c = tls.Certificates(str(tmp_path / "tls"))
    c.ensure()
    first = c.make_context()
    # chain with the leaf not first, key protected by a password
    info = c.install(b64(pki / "chain.pem"), b64(pki / "enc.key"), "geheim")
    assert info["own"] and "druck.firma.local" in info["names"] and "192.0.2.10" in info["names"]
    assert info["issuer"] == "CN=Test CA" and not info["self_signed"]
    stored = (tmp_path / "tls" / "server.crt").read_text()
    assert stored.index("MII") == stored.index(pki.joinpath("srv.crt").read_text().split("\n")[1][:20])  # leaf first
    assert c.context is not first                          # new connections get a fresh context
    assert c.install(b64(pki / "srv.der"), b64(pki / "srv.key"), "")["own"]
    assert c.install(b64(pki / "srv.pfx"), "", "geheim")["own"]
    leftovers = [f for f in os.listdir(tmp_path / "tls") if f.startswith(".") or f.endswith(".new")]
    assert leftovers == []
    back = c.remove_own()
    assert not back["own"] and back["self_signed"] and not os.path.exists(c.own_marker)


@pytest.mark.parametrize("cert,key,password,error", [
    ("srv.crt", "other.key", "", "tls_key_mismatch"),
    ("srv.crt", "enc.key", "falsch", "tls_key_unreadable"),
    ("srv.pfx", None, "falsch", "tls_pfx_failed"),
    ("ext", "srv.key", "", "tls_cert_unreadable"),
])
def test_refusals_keep_the_current_certificate(tmp_path, pki, cert, key, password, error):
    c = tls.Certificates(str(tmp_path / "tls"))
    c.ensure()
    before = (tmp_path / "tls" / "server.crt").read_bytes()
    with pytest.raises(AppError) as e:
        c.install(b64(pki / cert), b64(pki / key) if key else "", password)
    assert e.value.key == error
    assert (tmp_path / "tls" / "server.crt").read_bytes() == before and not c.own
    assert [f for f in os.listdir(tmp_path / "tls") if f.startswith(".")] == []


def test_upload_limits(tmp_path):
    c = tls.Certificates(str(tmp_path / "tls"))
    for cert, key in (("not base64!", ""), ("", ""), (base64.b64encode(b"x" * 70000).decode(), "")):
        with pytest.raises(AppError) as e:
            c.install(cert, key, "")
        assert e.value.key == "tls_unreadable"


class _Transport:
    def __init__(self):
        self.out, self.closed = b"", False

    def write(self, data):
        self.out += data

    def close(self):
        self.closed = True

    def get_extra_info(self, name):
        return ("192.0.2.10", 8631) if name == "sockname" else None


@pytest.mark.parametrize("request_head,location", [
    (b"GET /settings?x=1 HTTP/1.1\r\nHost: druck.firma.local:8631\r\n\r\n", "https://druck.firma.local:8631/settings?x=1"),
    (b"GET / HTTP/1.1\r\nHost: [fe80::1]:8631\r\n\r\n", "https://[fe80::1]:8631/"),
    # a forged Host or path never ends up in the answer
    (b"GET /x HTTP/1.1\r\nHost: evil.example\r\nX: y\r\nHost: a b\r\n\r\n", "https://192.0.2.10:8631/x"),
    (b"GET http://evil/ HTTP/1.1\r\nHost: druck:8631\r\n\r\n", "https://druck:8631/"),
    (b"GARBAGE\r\n\r\n", "https://192.0.2.10:8631/"),
])
def test_plain_http_is_redirected_to_https(request_head, location):
    p = _Redirect(8631)
    t = _Transport()
    p.connection_made(t)
    p.data_received(request_head[:5])
    assert t.out == b""                                     # waits for the whole head
    p.data_received(request_head[5:])
    assert t.out.startswith(b"HTTP/1.1 301 ") and t.closed
    assert f"\r\nLocation: {location}\r\n".encode() in t.out


def test_pem_blocks_are_found_in_one_pass():
    c1, c2 = b"-----BEGIN CERTIFICATE-----\nA\n-----END CERTIFICATE-----", b"-----BEGIN CERTIFICATE-----\nB\n-----END CERTIFICATE-----"
    k = b"-----BEGIN PRIVATE KEY-----\nK\n-----END PRIVATE KEY-----"
    data = b"Bag Attributes\n" + c1 + b"\n" + k + b"\n" + c2 + b"\n-----BEGIN CERTIFICATE-----\nunfinished"
    assert tls.pem_blocks(data, (b"CERTIFICATE",)) == [c1, c2]
    assert tls.pem_blocks(data, (b"PRIVATE KEY",)) == [k]
    hostile = b"-----BEGIN CERTIFICATE-----" * 3000           # stays fast: no backtracking
    assert tls.pem_blocks(hostile, (b"CERTIFICATE",)) == []
