"""Sign-in with OpenID Connect against a small provider over real TLS (needs the openssl program)."""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import ssl
import subprocess
import threading
import time
import urllib.parse

import pytest

from app import oidc
from app.i18n import AppError


class Provider(http.server.BaseHTTPRequestHandler):
    s: dict = {}

    def log_message(self, *a):
        pass

    def _json(self, data, status=200):
        raw = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        s = self.s
        if self.path == "/.well-known/openid-configuration":
            self._json({"issuer": s.get("says", s["url"]), "authorization_endpoint": s["url"] + "/auth",
                        "token_endpoint": s["url"] + "/token",
                        **({"userinfo_endpoint": s["url"] + "/me"} if s["userinfo"] is not None else {})})
        elif self.path == "/me" and self.headers["Authorization"] == "Bearer access":
            self._json(s["userinfo"])
        else:
            self._json({"error": "x"}, 404)

    def do_POST(self):
        s = self.s
        form = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers["Content-Length"])).decode()))
        s["form"], s["auth"] = form, self.headers.get("Authorization", "")
        challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=").decode()
        if challenge != s["challenge"] or form["code"] != "good":
            return self._json({"error": "invalid_grant"}, 400)
        now = int(time.time())
        claims = {"iss": s["url"], "aud": "spool", "sub": "42", "exp": now + 60, "iat": now, "nonce": s["nonce"],
                  "preferred_username": "anna", **s["claims"]}
        body = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=").decode()
        self._json({"access_token": "access", "id_token": f"e30.{body}.x"})


@pytest.fixture
def provider(tmp_path):
    crt, key = str(tmp_path / "c.crt"), str(tmp_path / "c.key")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", crt, "-days", "2",
                    "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"], check=True, capture_output=True)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(crt, key)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    Provider.s = {"url": f"https://localhost:{srv.server_port}", "claims": {}, "userinfo": {"sub": "42", "groups": ["Druck-Admins"]},
                  "ca": open(crt).read()}
    yield Provider.s
    srv.shutdown()


def conf(s, **more):
    return oidc.clean({"issuer": s["url"], "client_id": "spool", "client_secret": "geheim:1", "admin_group": "druck-admins",
                       "ca_pem": s["ca"], **more})


def start(s, flows, c=None):
    target, browser = flows.start(c or conf(s), "https://druck.firma.local:8631/api/oidc/callback")
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(target).query))
    s["challenge"], s["nonce"] = q["code_challenge"], q["nonce"]
    assert q["code_challenge_method"] == "S256" and q["scope"] == "openid profile email groups"
    return q["state"], browser


def test_sign_in_with_groups_from_userinfo(provider):
    flows = oidc.Flows()
    state, browser = start(provider, flows)
    assert flows.finish(state, "good", browser) == "anna"
    assert base64.b64decode(provider["auth"].split()[1]) == b"spool:geheim%3A1"      # RFC 6749 2.3.1
    assert "client_secret" not in provider["form"]
    with pytest.raises(oidc.OidcError) as e:                                          # a state works once
        flows.finish(state, "good", browser)
    assert e.value.key == "oidc_state"


def test_another_browser_cannot_finish_the_sign_in(provider):
    flows = oidc.Flows()
    state, _ = start(provider, flows)
    with pytest.raises(oidc.OidcError) as e:
        flows.finish(state, "good", "other")
    assert e.value.key == "oidc_state"


@pytest.mark.parametrize("claims, userinfo, key", [
    ({}, {"sub": "42", "groups": ["users"]}, "oidc_not_member"),
    ({}, {"sub": "42"}, "oidc_not_member"),
    ({"groups": ["druck-admins"]}, {"sub": "43", "groups": ["druck-admins"]}, "oidc_token"),
    ({"aud": "other"}, None, "oidc_token"),
    ({"aud": ["spool", "other"]}, None, "oidc_token"),
    ({"iss": "https://evil.example"}, None, "oidc_token"),
    ({"nonce": "x"}, None, "oidc_token"),
    ({"exp": 1}, None, "oidc_token"),
    ({"exp": True}, None, "oidc_token"),
    ({"iat": 9999999999}, None, "oidc_token"),
])
def test_refused(provider, claims, userinfo, key):
    provider["claims"], provider["userinfo"] = {"groups": ["druck-admins"], **claims} if userinfo is None else claims, userinfo
    flows = oidc.Flows()
    state, browser = start(provider, flows)
    with pytest.raises(oidc.OidcError) as e:
        flows.finish(state, "good", browser)
    assert e.value.key == key


def test_groups_in_the_id_token_and_nested_claims(provider):
    provider["claims"], provider["userinfo"] = {"realm_access": {"roles": ["druck-admins"]}}, None
    flows = oidc.Flows()
    state, browser = start(provider, flows, conf(provider, groups_claim="realm_access.roles", client_secret=""))
    assert flows.finish(state, "good", browser) == "anna"
    assert provider["auth"] == "" and provider["form"]["client_id"] == "spool"        # public client: PKCE only


def test_certificate_and_issuer_are_checked(provider):
    with pytest.raises(oidc.OidcError) as e:
        oidc.discover(conf(provider, ca_pem=""))
    assert e.value.key == "oidc_cert"
    provider["says"] = "https://other.example"
    with pytest.raises(oidc.OidcError) as e:
        oidc.discover(conf(provider))
    assert e.value.key == "oidc_issuer"


@pytest.mark.parametrize("change", [{"issuer": "http://auth.firma.local"}, {"issuer": "https://a@b"}, {"admin_group": " "},
                                    {"client_id": ""}, {"scopes": "a\"b"}, {"groups_claim": "a b"}, {"ca_pem": "x"},
                                    {"issuer": "https://auth.firma.local/\r\nX: y"}])
def test_settings_are_checked(change):
    with pytest.raises(AppError):
        oidc.clean({"issuer": "https://auth.firma.local", "client_id": "c", "admin_group": "g", **change})


def test_the_secret_never_reaches_the_interface():
    c = oidc.clean({"issuer": "https://auth.firma.local", "client_id": "c", "admin_group": "g", "client_secret": "geheim"})
    assert "geheim" not in json.dumps(oidc.public(c)) and oidc.public(c)["client_secret_set"] is True
