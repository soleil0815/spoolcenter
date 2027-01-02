# Spool Center

Changes: see [CHANGELOG.md](CHANGELOG.md). · [Deutsche Version](README.de.md) ·
**Manual:** [online](app/static/help/manual.en.md) · [PDF](app/static/help/SpoolCenter-Manual.pdf) – also under *Help* in the web interface

A modern print server built on CUPS – with a web interface that is actually
pleasant to use. Enter a printer's IP address, Spool Center reads model, trays,
duplex and supply levels by itself, shares the queue on the network and
generates ready-made scripts to install the printers on Windows clients.

The web interface is available in **English and German**.

> **Note:** Spool Center was built primarily for my own use. If you use it,
> you do so at your own risk.

<p align="center">
  <img src=".github/readme/printers-en.png" alt="Printers with supply levels, sharing switch and client address" width="100%"><br>
  <sub>Printers with supply levels, sharing switch and the address for clients</sub>
</p>

<table>
  <tr>
    <td width="50%"><img src=".github/readme/add-en.png" alt="Add printer – enter the address, Spool Center reads the rest"><br><sub>Add printer – enter the address, Spool Center reads the rest</sub></td>
    <td width="50%"><img src=".github/readme/deploy-en.png" alt="Windows deployment – tick printers, get a script for Group Policy or Intune"><br><sub>Windows deployment – tick printers, get a script for Group Policy or Intune</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src=".github/readme/log-en.png" alt="Log – who printed how many pages from which computer"><br><sub>Log – who printed how many pages from which computer</sub></td>
    <td width="50%"><img src=".github/readme/printers-de.png" alt="The same interface in German"><br><sub>The same interface in German</sub></td>
  </tr>
</table>

## New: printer deployment by Group Policy

The printer deployment of Group Policy Preferences does not exist for IPP printers. Spool Center brings
it back – as an **ADMX template** and a fixed **agent** that you bring into the domain **once**. After
that you assign printers in Group Policy only; no script has to be generated again when printers are
added or removed.

1. Download **Template and agent (ZIP)** under *Deployment* in Spool Center or from the
   [release page](https://github.com/soleil0815/spoolcenter/releases/latest)
   (`spoolcenter-gpo-en.zip` / `spoolcenter-gpo-de.zip`; the template is bilingual).
2. Copy `PolicyDefinitions` into the central store, put the agent e.g. into NETLOGON.
3. In a GPO, have the agent start as SYSTEM – as a startup script or, for laptops with VPN, as an
   immediate task.
4. Under *Administrative Templates → Spool Center*, enter the server and maintain the list
   **queue → AD groups**.

- **Targeted:** every computer only gets the printers of its AD groups, nested groups included – like
  item-level targeting, just for IPP.
- **Multi-tenant:** the lists of several GPOs add up – one GPO per department, site or admin.
- **Cleans up by itself:** a computer taken out of a group loses the printer, without a restart.
  Without a domain controller or server, nothing is removed.
- **On the road too:** the agent runs every 30 minutes and adds printers as soon as the VPN is up.
- **Smooth switch:** printers from the previous Windows script are taken over. Simple deployment by
  script stays for small sites.
- **Hardened:** runs in Constrained Language Mode (AppLocker, App Control); dry run with `-Check`.

### What it looks like

<img src=".github/readme/gpo-page-en.png" alt="Deployment → Windows: Group Policy in Spool Center: download template and agent, below the queue names" width="100%">

One GPO for the computers with the server, the printer list and, for the users, the default printer
(settings report of Group Policy Management, example values):

<img src=".github/readme/gpo-policy-en.png" alt="Settings report: Spool Center server print.company.local, printer list lab-color → GG-Print-Lab, accounts → GG-Print-Accounts and GG-Print-Management, reception without group; default printer reception" width="100%">

Starting the agent – as a startup script for computers on site and also as an immediate task for
laptops with VPN (it runs at every Group Policy refresh, so also as soon as the VPN is up):

<img src=".github/readme/gpo-task-en.png" alt="Immediate task as NT AUTHORITY\SYSTEM with highest privileges, powershell.exe with the agent from NETLOGON, not on AC power only, not apply once; plus the startup script" width="100%">

### Examples

| You want … | How |
|---|---|
| **all printers on all computers** (small office) | GPO on the computers' OU, enter all queues under **Printers**, leave the right side empty. |
| **printers per floor or department** | One AD group per printer, e.g. `GG-Print-Lab`. In **Printers**: `lab-color` → `GG-Print-Lab`. Put the computer accounts in the group – nested groups count. When a computer changes group, the printer follows at the next run. |
| **one printer for several groups** | Separate the groups with commas: `accounts` → `GG-Print-Accounts, GG-Print-Management`. |
| **several departments or tenants with their own admins** | Set the **Spool Center server** once in a GPO on the domain. Each department gets its own GPO on its OU with only the list **Printers**. The lists add up on the computer. |
| **laptops working over VPN** | Also start the agent as an **immediate task** (picture above). It sets up the printers as soon as the VPN is up and then runs every 30 minutes by itself. |
| **a default printer per user group** | In a GPO for the users, **Default printer** with the queue name; limit it to the group with security filtering. |
| **keep the assignment in Spool Center instead** | In **Spool Center server**, tick "Assignment from Spool Center instead of the list", leave the list empty and set the AD groups at the printer in Spool Center. Never both. |

### Common pitfalls

- **Logon script instead of startup script:** the agent must run under *Computer Configuration* as
  **SYSTEM**, otherwise it may not set up printers for the whole computer.
- **Immediate task with `%LogonUser%`:** set the user account to `NT AUTHORITY\SYSTEM`.
- **"Only on AC power"** under Conditions: switch it off, otherwise it does not run on laptops on battery.
- **List and "Assignment from Spool Center" at once:** with the box ticked, the list is not used.
- **IP address instead of name** with encrypted printing: the name must match the certificate – best
  enter the full name.
- **Testing without risk:** `spoolcenter-agent.ps1 -Check` in a PowerShell as administrator shows the
  policy, the computer's groups and what the agent would do, without changing anything.

More in the manual: [Deployment by Group Policy](app/static/help/manual.en.md#deployment-by-group-policy).

## Features

- **Query printers:** enter an IP or host name, Spool Center reads model,
  paper trays, sizes, duplex, color and status via IPP.
- **Search the network:** finds printers in your own network and in other subnets
  (e.g. one only for printers), with model and location; those already set up are
  skipped. Only the printing ports 631 and 9100 are checked.
- **Driverless:** queues via IPP Everywhere, no vendor drivers needed.
- **Drivers by model:** for older printers (e.g. on a router's port 9100),
  search the installed drivers by model – including HP's hpcups driver for
  practically all HP printers. The driver can be changed later without
  recreating the queue.
- **One queue per tray:** defaults (tray, size, duplex, color) per queue,
  e.g. "Kyocera tray 2 – color – duplex".
- **Sharing switch:** shared printers are announced via Bonjour/AirPrint.
  Macs, iPhones and iPads find them without drivers.
- **Mac deployment:** the same as a shell script – run it with `sudo` or distribute it
  via MDM; the printers come driverless with duplex and trays.
- **Windows deployment:** tick printers, generate a script, done. For Group
  Policy (computer startup script) and Intune. It may run at every start,
  notices changed addresses and can remove old printers. A second small
  script optionally sets the default printer. Sets can be saved as templates
  ("Administration", "Lab" …).
- **Deployment by Group Policy:** an ADMX template and a fixed agent, imported once –
  then assign printers and AD groups in Group Policy only, like Group Policy
  Preferences used to, without new scripts.
- **Active Directory in the web interface:** admin sign-in, AD groups picked from the
  directory; LDAPS, StartTLS or Kerberos (no certificate on the domain controllers,
  signed and sealed). Spool Center fetches the domain controllers' certificate at the
  push of a button – with the fingerprint to compare.
- **Printers by AD group:** one script for all computers – every Windows computer
  and Mac in the domain only gets the printers of its AD groups (nested ones too),
  like the item-level targeting that does not exist for IPP printers.
- **Supply levels:** toner, drum etc. as bars, if the printer reports them via IPP.
- **Jobs:** hold, resume, cancel, redirect to another printer.
- **Log:** who printed how many pages when and from which computer (host name via DNS or Bonjour),
  exportable as CSV. Document names
  are hidden by default (privacy).
- **Monitoring:** page counter, serial number and remaining pages by SNMP (v1, v2c, v3); reports and
  immediate messages by e-mail, e.g. to a ticket system.
- **Data protection sheet:** an entry for the record of processing activities (Art. 30
  GDPR), filled in from the settings, to complete and print.
- **Backup:** printers, defaults, settings and templates as a file.
- **Diagnostics:** findings at a glance and an anonymized diagnostic package (ZIP) to pass on
  when you need help – also from the command line: `docker exec spoolcenter spoolcenter-diagnose`.
- **Sign-in:** local admin (always available, also as emergency login),
  optionally Active Directory.
- **Redundancy (optional):** two servers share one address. If the active one
  fails, the other takes over within seconds; the configuration is copied
  automatically. Set up in the web interface with a pairing code. See
  [Redundancy](#redundancy-two-servers).
- **Help:** the complete manual in the web interface, also as a PDF.

## Quick start

You only need `docker-compose.yml` and `.env` on the server:

```sh
mkdir spoolcenter && cd spoolcenter
curl -fsSLO https://raw.githubusercontent.com/soleil0815/spoolcenter/main/docker-compose.yml
curl -fsSL -o .env https://raw.githubusercontent.com/soleil0815/spoolcenter/main/.env.example
docker compose up -d
docker compose logs spoolcenter | grep "setup code"
```

Then open `https://SERVER-IP:8631` (the browser warns once about the self-signed certificate), enter the setup code and create the admin
account. The code is also stored in `data/app/setup-code.txt` and becomes
invalid once the admin exists.

Updates: `docker compose pull && docker compose up -d` (or via Dockhand/Watchtower).
Images are built for `linux/amd64` and `linux/arm64`.

### With Podman, without root

Spool Center also runs with Podman **without root** as a systemd service (Quadlet). The CI checks this on every change.

```sh
# once as root: open the printing port 631 for normal users, keep the service running without a login
echo 'net.ipv4.ip_unprivileged_port_start=631' | sudo tee /etc/sysctl.d/90-spoolcenter.conf
sudo sysctl --system
sudo loginctl enable-linger "$USER"

mkdir -p ~/spoolcenter/data ~/.config/containers/systemd
curl -fsSL -o ~/.config/containers/systemd/spoolcenter.container \
  https://raw.githubusercontent.com/soleil0815/spoolcenter/main/podman/spoolcenter.container
systemctl --user daemon-reload
systemctl --user start spoolcenter
podman logs spoolcenter 2>&1 | grep "setup code"
```

Updates: `podman auto-update`. Redundancy with two servers is not possible this way – the shared address needs
root on the server's network card.

### Versions and security updates

| Tag | Meaning |
|---|---|
| `latest` | newest version including its newest security update – recommended |
| `0.2` | newest build of a minor version |
| `0.2.1` | exactly this release |
| `0.2.1-s1`, `-s2` … | security updates of a release: same program, newer packages |

If you build Spool Center into a product of your own, better use a fixed tag (`0.2.1-s1`) or the digest and update
deliberately. For this purpose there are also [setting up from a file](spoolcenter.example.toml), API tokens, sign-in with
OpenID Connect and the switch **Only encrypted printing** – see the manual.

Spool Center looks at GitHub once a day and tells you when there is a newer version; nothing is installed by itself, and
nothing about the server is sent.

New versions are published by hand (release workflow). Once a month, on **patch day** (the second Tuesday),
the image of the newest release is rebuilt with the latest Debian and Python packages, tested and published as
`<version>-s<n>` – only if something actually changed. The published image is scanned for known
vulnerabilities every day; a HIGH/CRITICAL vulnerability with a fix starts this security update right away instead
of waiting for patch day (if the fix is not available yet, nothing is published and the next day tries again). Security updates are listed on the [release page](https://github.com/soleil0815/spoolcenter/releases).

### Requirements

- Linux server or NAS with Docker or Podman (host networking is required), any 64-bit CPU
  (x86-64 or ARM64).
- About 50 MB of memory while running – plan 256 MB, better 512 MB, because
  converting large print jobs briefly needs more. Disk: about 360 MB for the
  image, a few to some tens of MB for `./data`, and at least 1 GB free for waiting print jobs.
- Ports **631** (printing) and **8631** (web interface) must be free. If
  CUPS is installed on the server, remove it completely – on Debian/Ubuntu
  removing the package `cups` is not enough:
  `sudo apt remove cups-daemon cups-browsed` and, if port 631 is still taken,
  `sudo systemctl disable --now cups.socket cups.service`.
- If the server already runs an `avahi-daemon` (many Linux desktops, Synology
  with Bonjour enabled), set `BONJOUR=host` and uncomment the `/run/dbus` line
  in `docker-compose.yml`. Otherwise two mDNS responders compete.
  **Note:** with this mount, the container's root user (CUPS runs as root and
  answers every print client) is also root on the host's system D-Bus, so a
  security hole in CUPS would reach the host. Prefer switching the host's
  avahi off (`sudo systemctl disable --now avahi-daemon.socket avahi-daemon`)
  and keeping `BONJOUR=true`; use `host` only where that is not possible.
- Firewall: TCP 631 and 8631, UDP 5353 for Bonjour.

## Adding printers on clients

| Client | How |
|---|---|
| Windows 10/11 | Script from "Deployment" (GPO/Intune) or manually: *Add printer → "Select a shared printer by name"* with the shown address `http://server:631/printers/NAME` |
| macOS, iPhone, iPad | find shared printers automatically (Bonjour/AirPrint, same subnet) |
| Linux | found via Bonjour, or `ipp://server:631/printers/NAME` |

Bonjour only reaches the borders of the subnet. In other VLANs or a guest
Wi-Fi add printers by their address.

### Which Windows versions work?

For the Group Policy agent and the Windows script:

| Windows | Status |
|---|---|
| Windows 11, Windows Server 2025 and 2022 | **Tested:** set up, print, change the address, remove – the servers automatically with every change, Windows 11 by hand |
| Windows 10 version 21H2 and later, also LTSC 2021 | **Tested by hand** (LTSC 2021 with current Windows updates): set up, two-sided printing is offered |
| Older, e.g. Windows Server 2019 and Windows 10 LTSC 2019 | **Not supported.** The agent still tries an older way, see the manual |

### Windows scripts in detail

- **Main script:** installs the printers machine-wide as IPP printers with the
  built-in IPP class driver (the same as `Add-Printer -IppURL`). It needs administrator rights, so use it
  as a *computer startup script* (runs as SYSTEM) or as an Intune platform
  script in system context – not as a user logon script.
- The script notes "its" printers in the registry
  (`HKLM\SOFTWARE\SpoolCenter\Printers\<name>`, value `Entry` = marker and address) – Windows
  replaces the comment of an IPP printer with data from the printer. It never
  touches other printers with the same name, and installs one of its printers
  again if someone removed it. "Remove printers that
  are no longer included" only deletes Spool Center printers of this server.
- Log on the client: `%ProgramData%\SpoolCenter\deployment.log`
  (`verteilung.log` for scripts generated in German).
- **Default printer script:** the default printer is a per-user setting on
  Windows, so use this one as a user logon script. It appears as a second tab
  when a default printer is selected.
- Scripts are generated in the language of the web interface and saved as
  UTF-8 with BOM so that Windows PowerShell 5.1 reads non-ASCII names correctly.
- **Hardened PowerShell:** the scripts use no printer cmdlets, COM objects or .NET calls. They read,
  add and remove printers through the CIM classes `Win32_Printer` and `MSFT_Printer` (the method
  behind `Add-Printer -IppURL`), so they leave no warnings (event 4104) in the PowerShell log. With
  the execution policy `AllSigned`, sign the scripts with your own code signing certificate.

## Settings (.env)

All values with explanations are in `.env.example`. The most important ones:

| Variable | Default | Meaning |
|---|---|---|
| `WEB_PORT` | 8631 | port of the web interface |
| `CUPS_PORT` | 631 | print port for clients |
| `BONJOUR` | true | `true`, `host` or `false` |
| `ALLOW_FROM` | all | who may print, e.g. `192.168.10.0/24` |
| `JOB_HISTORY` | 30d | retention of the log |
| `PAPER_SIZE` | a4 | default paper for new queues (`a4`, `letter`, empty) |
| `POLL_INTERVAL` | 300 | supply level polling in seconds |
| `WEB_HTTPS` | true | HTTPS on the web port; `false` only behind a reverse proxy that does TLS |
| `TRUST_PROXY` | false | set to `true` behind exactly one reverse proxy (port 8631 reachable only from it) |
| `LDAP_*` | empty | Active Directory, see below |

### Active Directory

```env
LDAP_URL=ldaps://dc1.company.local
LDAP_DOMAIN=company.local
LDAP_BASE_DN=DC=company,DC=local
LDAP_ADMIN_GROUP=CN=Print Admins,OU=Groups,DC=company,DC=local
```

All members of the group may sign in, nested groups included. Passwords only
travel encrypted to the domain controller (`ldaps://` or `LDAP_STARTTLS=true`).
With your own certificate authority put the CA file into `data/` and set
`LDAP_CA_FILE=/data/company-ca.pem`.

### HTTPS

The web interface speaks HTTPS on port 8631 – no reverse proxy needed.
`http://` on the same port is redirected to `https://`. Until you store an own
certificate, Spool Center uses a self-signed one (renewed at container start when it
expires within 30 days). Under
*Settings → HTTPS certificate* you store your own: PEM or DER with key (an
encrypted key with its password), or a `.pfx`/`.p12` file. It takes effect at
once, without a restart – also for encrypted printing (ipps) on port 631, which
the Windows and Mac scripts use when "Encrypted" is switched on.

**Behind a reverse proxy** that does TLS itself: set `WEB_HTTPS=false` and
`TRUST_PROXY=true`, so cookies are marked `Secure` and origin checks and login
throttling see the real client. Then open port 8631 in the firewall for the
proxy only.

## Redundancy (two servers)

Two Spool Center servers can share one **shared address** that clients print
to. keepalived (VRRP) inside the container moves it to the other server within
seconds if the active one fails. Printers, templates and settings are changed
on the active server and copied to the passive one automatically; only the
active server announces the printers via Bonjour, on both under the same name.
The Windows scripts point to the shared address.

Everything is set up in the web interface, no files to edit: on the first
server *Settings → Redundancy → Make master* with a free third address – it
shows a pairing code. On the second server, enter the first server's address
and the code and click *Pair*. Requirements, keeping your current address,
what happens when, security and troubleshooting are in the manual, chapter
**[Redundancy](app/static/help/manual.en.md#redundancy-two-servers)**.

## Data

Everything lives in `./data`:

| Folder | Content |
|---|---|
| `data/cups` | CUPS configuration, queues, printer descriptions |
| `data/spool` | waiting jobs and the job log |
| `data/app` | admin account, sessions, settings, templates, redundancy, program log |

Spool Center rewrites the CUPS configuration files at every start; settings
for the start belong in `.env`, everything else is set in the web interface.

## Security

- CUPS is administered exclusively through its local socket. The old CUPS web
  interface is switched off, and CUPS refuses administrative requests from the
  network.
- Admin passwords hashed with scrypt, server-side sessions, `HttpOnly` and
  `SameSite=Strict` cookies, CSRF token and origin check on every change,
  throttling after repeated failed logins.
- Strict Content Security Policy, no external scripts or fonts.
- The web interface runs as its own user without root privileges.
- With redundancy: every request and answer between the two servers is signed
  (HMAC-SHA256 with the random key from the pairing code) and, after pairing,
  only accepted from the partner's address; VRRP only runs between the two
  servers. Only the start script and keepalived keep `NET_ADMIN`. Details in
  the manual, section "Security of the redundancy".

## Development

```sh
pip install -r requirements.txt pytest pyflakes
python -m pytest -q
docker build -t spoolcenter:dev .
```

`tests/smoke.py` runs against a started container, `tests/cluster_e2e.py` against two containers
that it pairs through the web interface (pairing, sync, failover, no taking back, new code, making
the standby master); both are part of CI.

**Manual:** `app/static/help/manual.en.md` and `manual.de.md` are shown on the help page. After
changing them (or their pictures), run `python3 scripts/build_manual.py` (needs Playwright with
Chromium) to build the PDFs again – a test fails otherwise.

**Screenshots on this page:** `python3 scripts/readme_screenshots.py --password …` (needs Playwright
with Chromium) sets up neutral example printers – simulated by `scripts/ipp_sim.py`, no real printer
needed – in a fresh test instance and renews the images in `.github/readme/` (English and German).
The top of the script lists the example names and addresses it needs. Run it whenever the interface
changes visibly.

## License

Spool Center is free software under the **GNU Affero General Public License, version 3 or later**
(AGPL-3.0-or-later) – full text in [LICENSE](LICENSE).

In short: anyone may use, share and modify Spool Center, commercially too. Anyone who distributes a
**modified version** **or runs it on a network for others** must make the source code of that version available
under the same license. Spool Center comes with no warranty.

Version, license and a link to the source code are shown at the bottom of the sidebar and on the sign-in page.
Anyone running a **modified** version sets the address of their own source code with `SOURCE_URL` in `.env`.

The bundled IBM Plex fonts are licensed under the SIL Open Font License 1.1
([app/static/fonts/OFL-IBM-Plex.txt](app/static/fonts/OFL-IBM-Plex.txt)).

Security problems: see [SECURITY.md](SECURITY.md).

## Limitations

- No classic Windows print server (Samba/Point and Print with drivers) –
  deliberately IPP without drivers only.
- Supply levels only from printers that report them via IPP or SNMP.
- Raw queues are not suitable for Windows clients using the IPP class driver.
- CUPS 3 (without PPD files) will be supported once it is stable in Debian.
