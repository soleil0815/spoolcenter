"""Active Directory: settings, checks, LDIF reading, sealed password for the partner."""

from __future__ import annotations

import dataclasses

import pytest

from app import addir, cluster, config
from app.i18n import AppError


def test_settings_from_the_web_interface_are_checked():
    c = addir.clean({"hosts": "dc1.firma.local, dc2.firma.local:636", "mode": "ldaps", "domain": "Firma.Local",
                     "bind_user": "svc", "bind_password": "x"})
    assert c["hosts"] == ["dc1.firma.local", "dc2.firma.local:636"] and c["domain"] == "firma.local"
    assert c["base_dn"] == "DC=firma,DC=local"                      # from the domain
    assert addir.clean({"hosts": "dc1", "mode": "ldaps", "base_dn": "DC=x", "bind_user": "svc"}, keep_password="old")["bind_password"] == "old"
    assert addir.clean({"hosts": "dc1", "mode": "ldaps", "base_dn": "DC=x"})["bind_password"] == ""   # no account
    for bad in ({"hosts": "", "mode": "ldaps"}, {"hosts": "dc1;rm -rf", "mode": "ldaps"}, {"hosts": "dc1", "mode": "plain"},
                {"hosts": "192.0.2.1", "mode": "kerberos", "domain": "firma.local"},          # Kerberos needs names
                {"hosts": "dc1.firma.local", "mode": "kerberos"},                             # and the domain
                {"hosts": "dc1", "mode": "ldaps", "base_dn": "no dn"}):
        with pytest.raises(AppError):
            addir.clean(bad)


def test_dns_outside_the_domain_are_refused():
    conf = addir.ADConf(base_dn="DC=firma,DC=local")
    assert addir.check_dn(conf, "OU=Drucker,DC=firma,DC=local") == "OU=Drucker,DC=firma,DC=local"
    for bad in ("OU=Drucker,DC=evil,DC=local", "DC=local", "x", "OU=a,DC=firma,DC=local,DC=x"):
        with pytest.raises(AppError):
            addir.check_dn(conf, bad)


def test_ldif_of_ldapsearch():
    text = ("dn: CN=GG-Labor,OU=Druckergruppen,DC=firma,DC=local\nsAMAccountName: GG-Labor\ndescription: Laborflur\n\n"
            "dn:: Q049w4RyenRlLE9VPUcsREM9ZmlybWEsREM9bG9jYWw=\nsAMAccountName:: w4RyenRl\n\n"
            "# refldap://x\n")
    out = addir.parse_ldif(text)
    assert out[0] == {"dn": "CN=GG-Labor,OU=Druckergruppen,DC=firma,DC=local", "sAMAccountName": ["GG-Labor"],
                      "description": ["Laborflur"]}
    assert out[1]["dn"] == "CN=Ärzte,OU=G,DC=firma,DC=local" and out[1]["sAMAccountName"] == ["Ärzte"]


def test_settings_of_the_env_win_and_plain_ldap_is_refused(tmp_path):
    cfg = dataclasses.replace(config.load(), data_dir=str(tmp_path), ldap_url="ldap://dc1.firma.local",
                              ldap_base_dn="DC=firma,DC=local", ldap_admin_group="CN=g", ldap_domain="firma.local")
    conf = addir.current(cfg, None)
    assert conf.source == "env" and conf.mode == "plain" and not conf.login_enabled
    assert addir.login(conf, "user", "secret") is False
    with pytest.raises(AppError) as e:
        addir.connect(dataclasses.replace(conf, mode="plain", bind_user="svc", bind_password="x"))
    assert e.value.key == "ad_not_configured"                       # plain mode never counts as usable
    k = addir.current(dataclasses.replace(cfg, ldap_kerberos=True), None)
    assert k.mode == "kerberos" and k.login_enabled
    s = addir.current(dataclasses.replace(cfg, ldap_url="ldaps://dc1.firma.local:3269"), None)
    assert s.mode == "ldaps" and s.hosts == ["dc1.firma.local:3269"]
    assert addir.login(k, "user", "") is False                      # empty password: no anonymous bind


def test_password_for_the_partner_is_sealed():
    key = b"k" * 32
    blob = cluster.seal(key, "Svc-Passw0rt!")
    assert "Svc-Passw0rt" not in blob and cluster.unseal(key, blob) == "Svc-Passw0rt!"
    assert cluster.unseal(b"x" * 32, blob) is None                  # another pairing key
    tampered = blob[:-4] + ("AAAA" if blob[-4:] != "AAAA" else "BBBB")
    assert cluster.unseal(key, tampered) is None
    assert cluster.seal(key, "a") != cluster.seal(key, "a")         # a fresh nonce each time


def test_public_view_has_no_password():
    conf = addir.ADConf(source="ui", hosts=["dc1"], base_dn="DC=x", bind_user="svc", bind_password="geheim")
    assert "geheim" not in str(conf.public()) and conf.public()["bind_password_set"] is True
