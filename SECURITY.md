# Security policy

**Deutsch:** Sicherheitslücken bitte **nicht** als öffentliches Issue melden, sondern vertraulich über
[„Report a vulnerability“](https://github.com/soleil0815/spoolcenter/security/advisories/new) (Reiter *Security*
dieses Repositorys). Meldungen auf Deutsch oder Englisch sind willkommen.

## Reporting a vulnerability

Please do **not** open a public issue for security problems. Report them privately via
[“Report a vulnerability”](https://github.com/soleil0815/spoolcenter/security/advisories/new) on the *Security*
tab of this repository. Reports in English or German are welcome.

Helpful in a report:

- the Spool Center version (bottom of the sidebar, or the image tag, e.g. `0.2.0` or `0.2.0-s1`),
- what an attacker can do and what they need (network access only, or a signed-in administrator),
- steps to reproduce – ideally against a fresh installation with test printers, never with real data.

You will get an answer within a few days. Confirmed problems are fixed in a new version; the report stays
private until servers can update, and the CHANGELOG then credits you if you like.

## Supported versions

Only the newest version receives fixes – the image tag `latest` (and the newest `<major>.<minor>`, e.g. `0.2`).
Security updates of the packages inside the image appear automatically once a month on patch day (the second
Tuesday) and as soon as the daily scan finds a HIGH/CRITICAL vulnerability with a fix, as `<version>-s<n>`; servers that follow `latest` get them by themselves. An urgent fix can be published
in between by hand.

## Out of scope

- Vulnerabilities in the base image or in packages that the monthly security update already fixes – the
  published image is scanned with Trivy every day.
- Print jobs themselves: like every IPP print server, anyone allowed by `ALLOW_FROM` can print and see the
  shared queues. Restrict `ALLOW_FROM` to your networks.
- Problems that need administrator rights on the server or in Spool Center, or a modified installation.
- Missing hardening of your own environment (reverse proxy, TLS, firewall) – see the README.
- Redundancy: the configuration travels between the two servers signed, over HTTPS without certificate
  check or plain HTTP (it contains no passwords), and VRRP relies on a trustworthy local network – see the manual (app/static/help/manual.en.md),
  section "Security of the redundancy". Whoever knows a pairing code can pair a server; it is shown once, works for
  one pairing only (both servers then use a key derived from it) and should be treated like a password
  until then.
