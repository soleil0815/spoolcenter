"""The configuration file: reading and checking it, and API tokens and the admin it sets."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from app import configfile
from app.auth import Auth
from app.config import load
from app.db import Database
from app.i18n import AppError

GOOD = """
version = 1
remove_unlisted_printers = true

[settings]
public_host = "druck.firma.local"
encrypted_only = true

[admin]
username = "admin"
password_file = "{d}/admin"

[oidc]
issuer = "https://auth.firma.local"
client_id = "spoolcenter"
client_secret_file = "{d}/oidc"
admin_group = "druck-admins"

[[tokens]]
name = "havora"
scope = "admin"
token_file = "{d}/token"

[[printers]]
name = "buero"
display = "Büro 1. OG"
uri = "ipp://192.0.2.10/ipp/print"
groups = ["GG-Buero"]
defaults = {{ sides = "two-sided-long-edge" }}

[[printers]]
name = "hp"
uri = "socket://192.0.2.11"
driver = "model"
ppd = "drv:///hpcups.drv/hp-laserjet_1320_series.ppd"
"""


@pytest.fixture
def write(tmp_path):
    (tmp_path / "admin").write_text("ein-langes-passwort\n")
    (tmp_path / "oidc").write_text("geheim\n")
    (tmp_path / "token").write_text("t" * 40 + "\n")

    def _write(text, name="spoolcenter.toml"):
        f = tmp_path / name
        f.write_text(text.format(d=tmp_path) if name.endswith(".toml") else text)
        return str(f)
    return _write


def test_a_good_file(write, tmp_path):
    r = configfile.resolve(write(GOOD))
    assert r["errors"] == []
    c = r["config"]
    assert c["admin"]["password"] == "ein-langes-passwort" and c["oidc"]["client_secret"] == "geheim"
    assert c["tokens"][0]["token"] == "t" * 40 and c["exact"] is True and len(c["printers"]) == 2
    assert str(tmp_path / "token") in r["files"]            # a changed secret counts as a changed file


def test_the_same_as_json(write):
    r = configfile.resolve(write(json.dumps({"version": 1, "printers": [{"name": "a", "uri": "ipp://192.0.2.1/ipp/print"}]}),
                                 "s.json"))
    assert r["errors"] == [] and r["config"]["printers"][0]["name"] == "a"


@pytest.mark.parametrize("change, message", [
    (("version = 1", ""), "version = 1"),
    (("encrypted_only = true", "encryptd_only = true"), 'unknown name "encryptd_only"'),
    (("encrypted_only = true", 'encrypted_only = "yes"'), "must be true or false"),
    (("username = \"admin\"", ""), '"username" is missing'),
    (("{d}/admin", "{d}/nothing"), "file not found"),
    (("{d}/admin", "admin"), "absolute path"),
    (("https://auth", "http://auth"), "https://"),
    (("scope = \"admin\"", "scope = \"root\""), "read"),
    (("ipp://192.0.2.10", "http://192.0.2.10"), "must start with ipp://"),
    (("driver = \"model\"", ""), "needs \"driver\""),
    (("name = \"hp\"", "name = \"BUERO\""), "listed twice"),
    (("name = \"hp\"", "name = \"h p\""), "queue name"),
    (("sides =", "side ="), 'unknown default "side"'),
    (("[settings]", "[settings"), "spoolcenter.toml"),
    (("version = 1", "version = 1\nprinter = 3"), 'unknown name "printer"'),
])
def test_mistakes_are_named_and_nothing_is_used(write, change, message):
    assert change[0] in GOOD
    r = configfile.resolve(write(GOOD.replace(*change)))
    assert r["config"] == {} and any(message in e for e in r["errors"]), r["errors"]
    assert "geheim" not in " ".join(r["errors"]) and "ein-langes" not in " ".join(r["errors"])


def test_removing_unlisted_printers_needs_a_list(write):
    r = configfile.resolve(write("version = 1\nremove_unlisted_printers = true\n"))
    assert r["errors"] and r["config"] == {}


def test_check_and_resolve_as_programs(write, tmp_path):
    path = write(GOOD)
    run = lambda *a: subprocess.run([sys.executable, "-m", "app.configfile", *a], capture_output=True, text=True,  # noqa: E731
                                    cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ok = run("check", path)
    assert ok.returncode == 0 and "OK – 2 printers" in ok.stdout, ok.stdout + ok.stderr
    out, deps = tmp_path / "out.json", tmp_path / "deps"
    assert run("resolve", path, str(out), str(deps)).returncode == 0
    assert out.stat().st_mode & 0o777 == 0o600 and json.loads(out.read_text())["config"]["printers"]
    assert run("check", write(GOOD + "\nx =")).returncode == 1


@pytest.fixture
def auth(tmp_path, monkeypatch):
    monkeypatch.setenv("SPOOLCENTER_DATA", str(tmp_path))
    return Auth(Database(str(tmp_path / "s.db")), load())


def test_tokens_by_hand(auth):
    t = auth.create_token("Prüfung".replace("ü", "ue"), "read", 0)
    s = auth.token_session(t)
    assert s and s.read_only and s.source == "token" and s.username == "token:Pruefung"
    assert auth.token_session(t + "x") is None and auth.token_session("") is None
    assert t not in json.dumps(auth.tokens())
    auth.db.execute("UPDATE api_tokens SET expires = 1")
    assert auth.token_session(t) is None
    with pytest.raises(AppError):
        auth.create_token("pruefung", "admin", 0)
    auth.delete_token(auth.tokens()[0]["id"])
    assert auth.tokens() == []


def test_tokens_of_the_file_follow_the_file(auth):
    hand = auth.create_token("hand", "admin", 0)
    a, b = "a" * 40, "b" * 40
    assert auth.file_tokens([{"name": "havora", "scope": "admin", "token": a}]) is True
    assert auth.file_tokens([{"name": "havora", "scope": "admin", "token": a}]) is False
    assert auth.token_session(a) and not auth.token_session(a).read_only
    with pytest.raises(AppError) as e:
        auth.delete_token(next(t["id"] for t in auth.tokens() if t["from_file"]))
    assert e.value.key == "managed"
    auth.file_tokens([{"name": "havora", "scope": "read", "token": b}])              # rotated
    assert auth.token_session(a) is None and auth.token_session(b).read_only
    auth.file_tokens([])
    assert auth.token_session(b) is None and auth.token_session(hand)


def test_admin_of_the_file(auth):
    auth.ensure_setup_code()
    assert auth.file_admin("admin", "ein-langes-passwort") is True
    assert not auth.setup_required() and auth.authenticate("admin", "ein-langes-passwort") == ("local", "admin")
    token, _ = auth.create_session("admin", "local")
    assert auth.file_admin("admin", "ein-langes-passwort") is False and auth.get_session(token)
    assert auth.file_admin("admin", "ein-anderes-passwort") is True and auth.get_session(token) is None


def test_openid_sessions_end_when_it_is_switched_off(auth):
    auth.db.set_internal("oidc", {"issuer": "https://auth.firma.local"})
    token, _ = auth.create_session("anna", "oidc")
    assert auth.get_session(token)
    auth.db.set_internal("oidc", None)
    assert auth.get_session(token) is None


def test_the_example_file_is_valid(tmp_path):
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    text = open(os.path.join(root, "spoolcenter.example.toml"), encoding="utf-8").read()
    f = tmp_path / "s.toml"
    f.write_text(text, encoding="utf-8")
    assert configfile.resolve(str(f))["errors"] == []
    head, _, rest = text.partition("[settings]")
    (tmp_path / "secret").write_text("s" * 40)
    rest = "\n".join(line[1:] if line.startswith("#") and line[1:2] not in (" ", "") else line for line in rest.splitlines())
    rest = __import__("re").sub(r'(_file = )"[^"]+"', rf'\1"{tmp_path}/secret"', rest)
    f.write_text((head + "[settings]" + rest).replace("ca_file", "#ca_file"), encoding="utf-8")
    r = configfile.resolve(str(f))
    assert r["errors"] == [] and set(r["config"]) == {"exact", *configfile.SECTIONS, *configfile.LISTS}
