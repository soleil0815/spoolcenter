# Changelog

All notable changes to Spool Center. Security updates (`<version>-s<n>`: same
program, newer packages) are listed on the
[release page](https://github.com/soleil0815/spoolcenter/releases).

## Unreleased

## 0.24.3 – 2027-01-02

- **Group Policy agent (version 7) and Windows script:** printers set up over the older internet port of Windows, e.g. on a Windows 10
  without current updates, had no two-sided printing and stayed that way. After a Windows update they are now switched to
  the normal way; the previous printer stays until the new one is there.
- **Group Policy agent and Windows script:** if two runs wrote to the log at the same moment, most lines of both could be
  missing. The printers were not affected.
- Manual and README: a table of the Windows versions the agent is tested with.

## 0.24.2 – 2026-12-29

- **Group Policy agent (version 6):** on Windows Server 2022 a printer was not recognised if its queue name was already taken,
  e.g. by a printer added by hand: Windows then calls it "name (Copy 1)". The agent now recognises its printers by their address
  only and gives them the right name. Slow computers get more time after a repair.
- If Windows cannot install the queue of an IPP printer itself (seen and reproduced on Server 2022 with a second, newer package
  of the IPP Class Driver, event 215 with `0x80070002`), the agent puts the queue on the port with the installed driver. Colour
  and two-sided printing are kept.
- Windows Server 2019 and older, and as the last resort elsewhere: the agent uses the older internet port of Windows and says so
  in the log. Needs the Internet Printing Client; two-sided printing is usually missing there. Not tested on Server 2019 itself.
- If Windows sets such a printer up over remains of an earlier one, it does not read colour and two-sided printing from it (seen on
  a Server 2022). The agent notices, removes queue, device and port and sets it up once from scratch.
- Much faster on such a computer: about 7 instead of 45 seconds per printer after the first one.
- The agent and the Windows script check at the end whether the printers they set up are still there.
- Removing a printer also removes its Windows port if Windows leaves it behind.
- The log says so when the agent waits for another run.

## 0.24.1 – 2026-12-28

- **Group Policy agent (version 5): printers on Windows Server 2022 and Windows 10.** There Windows gives a new printer its own
  name first; the agent did not recognise it and reported an error. Replace `spoolcenter-agent.ps1` in the share.
- **Fixed: a printer could not be set up again** ("already exists", `0x80070010`), although it was nowhere to be seen – after
  removing or renewing a printer that had been used. Windows kept its port and pairing. The agent and the Windows script now
  restart the print spooler right before they remove a printer, and clear what earlier removals left behind.
- Two runs of the agent at the same time (scheduled task and Group Policy) no longer get in each other's way.
- **Fixed: with an empty printer list in the policy the agent stopped** and did not remove its printers.
- The agent's log shows the error code and the Windows version, and says so when a Windows is too old (Server 2019 and older).
- The agent is now tested on real Windows Server 2022 and 2025 with every change.
- Manual: new section "Windows servers and Windows 10".

## 0.24.0 – 2026-12-23

- **Printer data:** the overview shows page counter (with the last 30 days), serial number and, if the printer counts its
  supplies in pages, how many are left. Printers without IPP show supply levels if they answer to SNMP.
- **SNMP settings** (Settings → Monitoring): up to five communities and five SNMP v3 users (SHA-1/256/512, MD5; AES-128, DES),
  or an own access per printer. Spool Center only reads. Up to now only `public` was used, and only to find the model; now
  every printer is asked every five minutes. An empty list switches SNMP off.
- **E-mails about the printers:** a report every day, week or month, and messages at once when supplies run low or a printer has
  a fault. Off until switched on. They contain nothing about print jobs or users.
- **Fixed: "Toner empty" stayed after changing the toner.** CUPS keeps what a printer reported during its last job until the
  next one. While a printer is idle, only what the printer itself says now is shown – also for paper, covers and jams.
- "Read printer again …" says that nothing was changed when a printer does not provide enough for driverless printing, and
  that it is not needed after a toner change.
- Manual: what AirPrint, Bonjour and IPP are called with other manufacturers, and what may be switched off.

## 0.23.0 – 2026-12-23

- **Data protection sheet** (Settings → Data protection): an entry for the record of processing activities (Art. 30 GDPR),
  filled in from the present settings – what is stored, for how long, who can sign in, what is encrypted. Complete or
  correct it, then print it or save it as a PDF for the management or the data protection officer. Entries that have
  changed since the last time are marked. Part of the backup and copied to the second server with redundancy.
- **Fixed: names in the container log.** CUPS wrote user, computer and document name of every print job to the container log
  (`docker logs`), even with document names hidden and longer than `JOB_HISTORY`. It no longer does; the log in the web
  interface is unchanged. Older lines go when the container is recreated by the update, unless logs are collected elsewhere.

## 0.22.0 – 2026-12-22

- **Configuration file: only the address of a printer** (`address = "192.0.2.10"`). Spool Center asks the printer itself
  and takes driverless printing, the driver for exactly this model, or a description the printer provides. Without a sure
  answer it reports an error instead of guessing. Printers that are set up already are not asked again.
- **Printers that report too little for driverless printing** (e.g. a small Lexmark with AirPrint switched off) are now set
  up from their own IPP description by address, also in other subnets and without Bonjour.
- **Automatic backup** (Settings → Backup and diagnostics, off by default): writes the configuration to `data/backup` after
  every change and keeps the last 20 versions.
- **Download as configuration file:** the present setup as `spoolcenter.toml`, with which an empty server sets itself up.
- Restoring a backup now also restores Active Directory (without the password) if none is set up yet.

## 0.21.0 – 2026-12-22

- **Notice about new versions:** Spool Center looks at GitHub once a day and shows in the side bar when there is a newer
  version, in red if a security update was among them. "Check now" under Settings → General. Nothing is installed by
  itself and nothing about the server is sent; without internet access nothing changes.
- Deployment by Group Policy: the permanent notice about "Only encrypted printing" and older agents is gone; the manual
  explains it.

## 0.20.0 – 2026-12-22

- **"Driverless possible" now keeps its promise:** Query and the network search ask CUPS itself whether the printer
  reports everything needed. Before, e.g. a Lexmark MB2236adw with AirPrint switched off was offered as driverless, and
  creating the queue then failed. Now a driver by model is suggested right away, with a note why.
- **Settings in tabs**, like Deployment: General, Sign-in and API, Active Directory, HTTPS certificate, Redundancy, Backup
  and diagnostics. "More options" (Deployment, OpenID Connect) and the cards for OpenID Connect and API tokens are no
  longer folded away.

## 0.19.0 – 2026-12-22

- **Search the network for printers** (Add printer): in the server's own networks and in other subnets, e.g. one only for
  printers. Shows model, location and what the printer can do; one click takes it into the usual form. Printers that are
  already set up are skipped. Only the printing ports 631 and 9100 are checked, only in private networks and the server's
  own ones, and nothing is ever sent to port 9100.
- Printers without IPP (port 9100) tell their model and location by SNMP, so a fitting driver is suggested.
- "What's new" shows everything since 0.18 to somebody who updates from an older version, not only the newest entry.

## 0.18.1 – 2026-12-22

- **Mac script, default printer:** macOS ignores the default printer while "Last Printer Used" is chosen in System
  Settings. The script now switches this setting off when a default printer is selected, once per user and default
  printer; whoever switches it on again keeps it. Create the Mac script again to use this.

## 0.18.0 – 2026-12-22

- **Group Policy agent (version 4) and Windows script:** when a printer gets a new address (for example after switching
  on "Encrypted"), Windows 11 could report "The specified printer already exists" and name the new printer
  "QUEUE @ SERVER". Such a printer now gets its right name. The computer also checks first whether it can use the new
  address; if not (e.g. a certificate it does not trust), the working printer stays and the log says why. If renewing
  fails all the same, the old printer comes back. The default printer of the policy is set again right after a printer was
  set up, not only at the next sign-in. **Replace the agent on the share** with the one from Deployment.
- **What's new:** after an update every admin sees once what has changed and what has to be done.
- **Only encrypted printing (IPPS)**, a switch in the settings. New installations use it as soon as an own certificate is
  stored, existing ones stay as they are: the printing port then refuses connections without encryption;
  scripts and the agent use https:// by themselves. Spool Center offers it when an own certificate is stored.
- **Setting up from a file** (`CONFIG_FILE`, TOML or JSON): settings, admin, certificate, Active Directory, OpenID
  Connect, API tokens and printers. Changes are taken over without a restart, mistakes change nothing;
  `spoolcenter-config-check` checks a file beforehand. Template: `spoolcenter.example.toml`.
- **Sign-in with OpenID Connect** (Authelia, Keycloak, Entra ID …) for members of an admin group, with PKCE.
- **API tokens** for other programs, with the right to read or to manage.

- **Printers** shows the printer model for every printer: if the device does not tell it, it is taken from its
  model driver (e.g. "HP LaserJet 1320 Series"). **Edit** has a field **Printer model** for every printer,
  whatever its driver; it can be changed by hand, and empty means automatic again. The search field for
  drivers is now called "Search driver".

## 0.17.1 – 2026-12-22

- iPhone, iPad and Mac: no more repeated question whether a printer is still "the previously used printer with
  the same name". CUPS chose the certificate for encrypted printing by the name the network currently gave the
  server's address, and made another one for each new name (IPv4 or IPv6, DNS not reachable for a moment, a new
  DNS entry). Now one certificate is kept under every name and stays the same across restarts and updates; an
  own certificate is no longer missing for some names or for the first seconds after a start. After this update
  a device may ask one last time.

## 0.17.0 – 2026-12-22

- Deployment: **Windows: Group Policy** is the first tab, highlighted and marked as recommended; then Windows: script
  and Mac: script. Manual: a section on computers that are only in Entra ID (Intune), and up-to-date pictures –
  the screenshot script now makes them too.
- **Podman without root:** `podman/spoolcenter.container` runs Spool Center as a systemd service of a normal user
  (Quadlet). README and manual describe it; the CI runs the smoke test, a real print job, Bonjour and a restart
  with rootless Podman on every change. Redundancy still needs Docker.

## 0.16.0 – 2026-12-22

- More compact for many printers. **Deployment** shows one way at a time in tabs – Windows: script, Windows: Group
  Policy, Mac – and remembers the last one. The printers are a table with one line each (queue, location, AD
  groups) that scrolls by itself; the box in its head ticks all shown. Rarely needed options are folded away,
  with what is switched on visible in the heading; the script appears below. The set-up steps for Group
  Policy can be folded, and its queue table has a filter.
- **Printers** opens as a list from six printers on, as cards below that; a choice made by hand still wins.
  The list has one line per printer on wide screens.

- README: the section on Group Policy deployment gets pictures of the settings (drawn from the shipped
  template by `scripts/gpo_figures.py`, neutral example values), a table of examples – all printers for
  all, per floor, several groups, several departments or tenants, laptops with VPN, default printer per
  user group, assignment from Spool Center – and the common pitfalls.

## 0.15.0 – 2026-12-22

- Windows: removing a printer now removes it completely. Windows 11 creates an IPP device ("queue @ server",
  `SWD\IPP\…`) next to the queue; the Group Policy agent and the Windows script only deleted the queue, so
  the printer was still listed in Settings and Windows set it up again from that device at the next start.
  The device is found by the container of the queue or by its printer address – never by name alone, and
  never while another queue still uses it – and removed with `pnputil /remove-device`; a device that
  cannot be removed is logged. The same applies when a printer is renewed or taken over, and on
  `-Uninstall`. **Agent version 3:** put the new `spoolcenter-agent.ps1` on the share; generate the
  Windows scripts again.

## 0.14.0 – 2026-12-21

- Group Policy: the assignment of printers to AD groups is now kept in **one** place, either – or. Without
  the switch (recommended) only the list "Printers" in the GPO counts; an empty right side means every
  computer of the GPO, and the AD groups set at the printers in Spool Center are no longer used as a
  fallback. With the switch – now called "Assignment from Spool Center instead of the list 'Printers'" –
  every shared printer counts with the AD groups from Spool Center and the list is not used (the agent
  logs a note if it is filled). Without any printer list from the server yet, that mode removes nothing.
  Help texts of the template, the Deployment page, the field hint at the printer and the manual (with a
  comparison table) say so plainly. **Agent version 2:** put the new `spoolcenter-agent.ps1` on the share
  and copy `PolicyDefinitions` again (the value names are unchanged, existing GPOs keep their settings).

- Active Directory: **Fetch from the domain controller** – Spool Center connects to the domain controllers in
  the form (LDAPS or StartTLS) and offers the certificate to trust, with issuer, validity and the SHA-256
  and SHA-1 fingerprints for comparison. It prefers the root of the certificate authority (from the
  handshake or the issuer address in the certificate, http only, no redirects); otherwise – e.g. with
  Samba – the domain controllers' own certificates. The offer is checked with a real test connection to
  every domain controller beforehand, a name that does not match the certificate is reported, and
  nothing is stored before "Trust".
- Printers: the search field and the switch between cards and list are always there, not only from nine
  printers on; so is the filter under Deployment.
- README: a section on printer deployment by Group Policy.
- Manual: the connection types in the chapter Active Directory were rendered as one run-on line (nested
  list); now plain paragraphs.

- Manual, readme in the Group Policy package and the Deployment page: how to start the agent as an
  immediate task (Group Policy Preferences) for laptops with VPN, with every setting it needs – account
  SYSTEM, not on AC power only, not "apply once" – where to put the agent, how to test with `-Check`.
  "All shared printers" now says clearly that it adds to the list and that printers without AD groups go
  to every computer. Two new rows in Troubleshooting.

## 0.13.0 – 2026-12-21

- Deployment by Group Policy: an ADMX template (German and English) and a fixed agent script, downloaded
  once under Deployment (and attached to each release). In a GPO: the Spool Center server and a list
  queue → AD groups that adds up over several GPOs, or "all shared printers" with the AD groups from Spool
  Center; a default printer in the user part. The agent runs as SYSTEM at start-up and every 30 minutes
  (scheduled task), sets up what is assigned and removes what it set up itself and is no longer assigned;
  without a domain controller or without the server it removes nothing for that reason. It takes over
  printers of the generated script, keeps its copy and logs where only administrators write, and uses
  only what Constrained Language Mode allows. Spool Center serves the list of shared printers for it at
  /deploy/printers.json (read-only, also over plain HTTP – nothing else is answered that way).
- Active Directory in the web interface (Settings → Active Directory): domain controllers, connection,
  service account, admin group, own CA; the .env keeps working and wins when LDAP_URL is set. New
  connection "Kerberos" for domain controllers without a certificate: LDAP signed and sealed like on
  Windows (kinit, ldapsearch in the image). Settings go to the partner server, the password sealed with
  the pairing key; the backup file has no password.
- AD groups from the directory: choose the OUs with printer groups (a tree with ticks, several OUs for
  setups where every admin or client has their own), then pick groups at the printer with a search
  field instead of typing them.
- Fixed: signing in with an Active Directory account never worked – the connection check took the
  missing return value of ldap3's open() for a failure. Now tested against a real domain (Samba AD) with
  LDAPS, StartTLS and Kerberos.
- A plain HTTP connection let through for the health check now reaches nothing else.
## 0.12.0 – 2026-12-21

- Printers by AD group: a printer can get AD groups (Edit → AD groups). The Windows and Mac scripts then
  set it up only on computers whose computer account is in one of them, nested groups included – one
  script and one Group Policy for all computers instead of one per department. Groups are asked anew on
  every run; without a domain controller (VPN not up yet) the last known groups count and nothing is
  removed because of groups. Computers outside the domain only get printers without AD groups, unless
  "Computers outside the domain get all printers" is switched on (Intune / MDM assigns the scripts).
  Windows reads the groups with [adsisearcher], allowed in Constrained Language Mode; bound Macs with
  dscl. Both scripts have a check mode (-Check / --check) that changes nothing. Printers without AD
  groups and scripts without them work exactly as before.
- Printer overview for many printers: search (name, model, location, AD group …), a compact list view
  and pages. Deployment: filter field, "only ticked ones" and "tick all shown" for long printer lists.
- AD groups are part of backup and redundancy; the diagnostic package only counts them.
- Security updates without waiting: when the daily scan finds a HIGH/CRITICAL vulnerability with a fix in the
  published image, the security update starts right away instead of on the next patch day. If the fix is not
  available yet, nothing is published and the next daily scan tries again.

## 0.11.2-s2 – 2026-12-16

- Security update of 0.11.2: same program, newer packages:
  - deb login.defs 1:4.17.5-0+deb13u1
  - deb passwd 1:4.17.5-0+deb13u1
  - pip idna==3.22

## 0.11.2-s1 – 2026-12-09

- Security update of 0.11.2: same program, newer packages:
  - deb dbus 1.16.6-0+deb13u1
  - deb dbus-bin 1.16.6-0+deb13u1
  - deb dbus-daemon 1.16.6-0+deb13u1
  - deb dbus-session-bus-common 1.16.6-0+deb13u1
  - deb dbus-system-bus-common 1.16.6-0+deb13u1
  - deb libc-bin 2.41-12+deb13u6
  - deb libc6 2.41-12+deb13u6
  - deb libdbus-1-3 1.16.6-0+deb13u1

## 0.11.2 – 2026-12-08

- Manual: new section "One certificate for both servers" – DNS name for the
  shared address, one certificate with all names as alternative names on both
  servers, pointing the clients to the name, and changing the certificate
  without pairing again. The hint on the certificate card points to it.
- Manual: the server address for clients and the redundancy chapter now name
  the Mac script next to the Windows script.

## 0.11.1 – 2026-12-06

- Container log: the CUPS messages "CreateDevice failed: … org.freedesktop.ColorManager"
  are gone. CUPS tries to register every printer with colord (colour profiles),
  which a print server does not need and the image does not contain; the lines
  appeared at each start and each printer change. Printing was never affected.
- Diagnostic package: the place in the certificate subject (L=, ST=, street,
  postal code) and short host names (in "own certificate used for …" and the
  host name field) are now replaced by pseudonyms.

## 0.11.0 – 2026-12-05

Code audit 2026-12:

- CUPS: changing a queue's description or location over the network
  (IPP Set-Printer-Attributes) now needs administration from the server itself,
  like every other change. Before, any computer allowed to print could rename a
  queue for the clients and even add lines to the CUPS configuration.
- Creating a printer with an invalid default no longer leaves a half-created
  queue behind (error 500, "queue exists" on the next try); a restore with such
  a value or a template named twice no longer stops halfway.
- Sign-in: a user name typed in other upper/lower case no longer signs you out
  at once; Active Directory sessions end when AD sign-in is switched off, and a
  password change ends all other sessions. Failed attempts are counted before
  the password check (parallel guesses), and a flood of other names or
  addresses no longer resets the counters. With `TRUST_PROXY=true` the client
  address is the one the proxy added, not one the client sent.
- The program log no longer records the text typed as user name on a failed
  sign-in (often a password); the diagnostic package also hides user names of
  Active Directory sign-ins whose sessions have ended.
- Printers answering slowly or with broken data no longer stop the supply
  levels of all printers or block the web interface; "Read again" asks the
  queue's own address and port.
- Windows script: printers set up before the address changed (public address
  set later, redundancy) are renewed instead of skipped; names with letters such
  as "ł" work also when the script is copied and saved without BOM; two queues
  with the same display name are refused instead of replacing each other on
  every run.
- Redundancy: the server ends its pairing only when the partner says "not
  paired" for 10 minutes (such answers are unsigned; before, two answers 5
  seconds apart were enough).
- Interface: messages like "created" or "saved" are visible again after a
  dialog closes; on phones sign-out and language are shown and wide pages no
  longer scroll sideways.
- Security update: Python package updates are now recognised (the package list
  was empty since pip is removed from the image).

Suggestions from the audit, accepted:

- Redundancy: a pairing code works for one pairing only. Both servers derive a
  new key from it with one random value each; whoever sees the code later can
  neither pair a server nor speak for the partner (unless they
  also recorded the pairing traffic). When the standby leaves, the
  master waits with a new key (create a new code for the next standby). Older
  standby versions still pair with the code's key.
- Sign-in: wrong passwords lock only the address they come from (IPv6: its /64);
  for one user name across all addresses they only slow down (30 tries, then 5
  minutes), and a try refused by that brake does not count against the admin's
  own address. One address can no longer keep the admin locked out.
- Printers: two-sided as default now also marks the duplex unit as installed
  (Generic PostScript), so clients really get two-sided. A default once set can
  no longer be "reset" to a printer default that does not exist any more.
- Queues without extra data (made by hand or by older versions) keep their
  driver in backups, redundancy and "Read again" (read from CUPS instead of
  guessing; a description added by hand that is not installed fails visibly
  instead of becoming raw). Creating, renaming and deleting queues happen one at a time; a
  rename no longer loses jobs that arrive meanwhile; renaming onto a leftover
  entry works.
- Raw printers: the test page is refused with an explanation (it would print as
  garbage), the Mac script leaves raw queues out with a note, ports 9100–9109
  are always treated as raw (nothing is sent to them), and the status says
  "device not checked" instead of "ready" when nothing is known yet.
- Query: clear messages for an unknown name, a closed port (with the port you
  entered) and a port without IPP. CUPS refusals show CUPS's reason instead of
  a garbled "0x{status:04x}".
- Deleting a printer removes it from templates; a printer created again under
  the same name counts its version on, so Windows and Mac scripts set it up anew.
- Interface: frequent CUPS job messages in German and English; cancelling a job
  asks first ("Cancel job"); validation messages at the field; "Create" waits for
  a new query after the address changed; replacing a template asks first; the
  shared address of the redundancy is a visible value, not a hidden guess;
  keyboard: printer menu with arrow keys and focus return, deployment tabs with
  arrow keys, auto-refresh keeps the focus; stronger borders of inputs and
  switches; larger tap targets on touch screens.
- Mac script: a queue name with a dot ("Floor.1") gets a short checksum in its Mac
  name, so it can never meet another queue ("Floor_1"). Macs that have such a
  printer from an earlier script set it up once more under the new name; with
  "remove printers no longer included" the old one goes.
- `BONJOUR=host`: README, `.env.example` and manual explain that root in the
  container is then root on the host's D-Bus, and how to avoid it.
- Release workflow: changelog commit and tag are pushed (atomically) before the
  images, so a failed push publishes nothing; a re-run after a failed image push
  goes on with the images of that tag.

## 0.10.0 – 2026-12-02

- Deployment for the Mac: a shell script instead of the configuration profile.
  The profile from 0.9.0 did not set printers up on the Mac (the AirPrint
  payload only lists them for selection, the Printing payload falls back to a
  generic driver without duplex). The script uses `lpadmin -m everywhere`, like
  "Add printer → IP → AirPrint", so printers come with duplex and trays as
  Spool Center reports them – tested with the HP LaserJet 1320. It works like
  the Windows script: run it any number of times (sudo or MDM), renews changed
  printers, brings back removed ones, optionally removes Spool Center printers
  of this server that are no longer included, sets the default printer, and
  never touches other printers.
- Deployment page: Windows on top, Mac below, both with the same controls and
  the shared templates; no printer is ticked at first.

## 0.9.0 – 2026-12-02

- Deployment: configuration profile for Mac, iPhone and iPad. Tick the shared
  printers, download a .mobileconfig with them as AirPrint printers (address,
  printers/NAME, port, TLS) and install it by double-click or distribute it via
  MDM. The Mac then uses AirPrint with the capabilities Spool Center reports
  instead of the generic PostScript driver it picks for some models found by
  Bonjour; it also works across networks. A profile with the same name replaces
  the previous one. Manual: new chapter "Deployment for Mac, iPhone and iPad",
  including how to sign the profile.
- Deployment: "Encrypted" option for the Windows script (https:// / ipps) and
  the Mac profile (ForceTLS), off by default – it needs a certificate the
  clients trust. Templates remember it.
- An own HTTPS certificate now also serves encrypted printing (ipps) on the
  CUPS port: the start script hands it to CUPS under every name CUPS looks for
  and removes the copies again when you go back to self-signed.

## 0.8.2 – 2026-12-01

- Manual: new chapter "Experience with printer models" – tested settings for
  Lexmark XC9235, Lexmark MB2236adw and HP LaserJet 1320 (Windows, Mac,
  iPhone), why driverless entries in the driver list need the printer to be
  switched on, and what to do after a driver change.
- Manual and README: resource requirements (memory, disk, processor), measured
  in CI – the smoke test now reports image size and memory use.

## 0.8.1 – 2026-12-01

- Docker reported containers as "unhealthy" after updating from a version
  before 0.7.0 with Watchtower, Dockhand or similar tools: they recreate the
  container with its old settings, including the old health check, which asks
  http://127.0.0.1:PORT/healthz and then failed on the HTTPS redirect. A plain
  HTTP request for /healthz from the machine itself is answered again; all
  other plain HTTP requests are still redirected to https://.
- Diagnostic package: the driver of a queue set up from a driverless printer
  description named the printer's Bonjour address unchanged
  (driverless:ipps://NAME._ipps._tcp.local/); it is now anonymized like other
  host names. Driver and model fields are anonymized as well.
- Diagnostics: printer warnings such as toner-low-warning are now notes,
  printer errors (e.g. media-empty-error) stay warnings.

## 0.8.0 – 2026-12-01

- Diagnostics: Settings → Diagnostics checks the server and lists errors,
  warnings and notes (health check, CUPS and services, printers incl. the
  device ID Windows needs, jobs, certificate, redundancy, free space, log).
  **Download diagnostic package** makes an anonymized ZIP (summary, all
  details as JSON, newest log lines) to pass on when you need help: IP
  addresses, host names, e-mail addresses, AD paths and user names are
  replaced by stable placeholders; passwords, keys, codes, document names and
  job owners are never included. Also without the web interface:
  `docker exec spoolcenter spoolcenter-diagnose [--zip]`.
- The web interface's messages are also written to data/app/log/spoolcenter.log
  (at most about 3 MB), the container start to /run/spoolcenter/start.log –
  both go into the diagnostic package.

## 0.7.1 – 2026-12-01

- Windows could not set up a printer with the generic PostScript driver and
  reported the misleading "The printer already exists": its device ID lacked
  manufacturer and model, which Windows needs. Spool Center now adds them to
  the printer description when a queue is created, its driver is changed or
  it is reread – and once at start for existing queues. Defaults, address
  and the printer's UUID stay as they are.
- Renaming a queue copies its printer description byte for byte (non-UTF-8
  descriptions of some manufacturers were altered before).
- Printer card: the actions menu is no longer cut off at the bottom of the
  card; near the bottom of the window it opens upwards (#17).

## 0.7.0 – 2026-12-01

- HTTPS for the web interface on port 8631, no reverse proxy needed. Plain
  http:// on the same port is redirected to https://. A self-signed
  certificate is made (and renewed) automatically; an own certificate is
  stored under Settings → HTTPS certificate: PEM or DER with key (encrypted
  keys with their password) or a .pfx/.p12 file. Key and certificate are
  checked, the chain is put in order, and it takes effect at once without a
  restart. WEB_HTTPS=false keeps plain HTTP behind a reverse proxy.
- Redundancy partners talk over HTTPS too (falling back to HTTP for a
  partner with WEB_HTTPS=false); the HMAC signatures stay the proof.
- Health check of the container and keepalived work with HTTPS and ignore
  proxy settings from the environment.

## 0.6.0 – 2026-11-30

- Printer swapped (same address, other model): new menu item "Read printer
  again …". Driverless queues ask the device again, others get a fresh
  description from their driver; defaults that still exist are kept, the
  stored model is updated. The printer's version goes up, so Windows scripts
  created afterwards set this one printer up anew on the computers (with the
  new trays and options). Changing a printer's driver does the same. Printers
  never read again keep their registry entry – no reinstall after updating.
- Redundancy: the version is copied to the standby, which reads the printer
  again too.

## 0.5.1 – 2026-11-30

- Printer overview: each printer shows its defaults (duplex, colour, paper
  size, tray) without opening Edit. Read from the printer description and
  kept until the configuration changes (five minutes at most).

## 0.5.0 – 2026-11-30

- Edit printer: the queue name can now be changed. CUPS cannot rename queues,
  so Spool Center creates the queue anew under the new name (same address,
  printer description and defaults), moves waiting jobs, keeps paused / not
  accepting and removes the old queue; templates follow. A confirmation
  explains that clients need the new address.
- Driverless setup fails: the message now points to AirPrint – some printers
  (e.g. smaller Lexmark models) only report the needed details with AirPrint
  switched on. Also in the manual.

## 0.4.0 – 2026-11-30

- Redundancy is now set up entirely in the web interface (Settings →
  Redundancy): "Make master" on one server shows a pairing code (shown once,
  contains a random key); on the second server, enter the master's address
  and the code and click "Pair". The standby takes over the master's whole
  configuration. Buttons for a new pairing code (disconnects the standby),
  ending the redundancy, removing the pairing and making the standby the
  master. A server that was unpaired while it was off notices it at start and
  does not take the shared address. The CLUSTER_* settings in .env are gone
  (0.3.0 was out only for hours; set the redundancy up again in the web
  interface).
- docker-compose.yml grants NET_ADMIN by default; only the start script and
  keepalived keep it – CUPS, dbus, avahi and the web interface start without
  it.
- New page Help with the complete manual (English and German), also as PDF
  (SpoolCenter-Manual.pdf, SpoolCenter-Handbuch.pdf) – replaces
  docs/redundancy.md.

## 0.3.0 – 2026-11-30

- Redundancy (optional): two servers share a floating address (keepalived/VRRP
  inside the container, unicast between the two). If the active server fails,
  the standby server takes over within seconds; it does not hand the address
  back when the other one returns. Printers (including defaults and paused
  state), templates and settings are changed on the active server and copied
  to the standby server, signed with a shared key and accepted only from the
  partner; the standby server is read-only and repairs a configuration that
  differs. Only the active server announces Bonjour, on both under the same
  name. Windows scripts point to the floating address. Before starting, the
  server checks that the floating address is free. Status under Settings,
  manual in docs/redundancy.md (English) and docs/redundancy.de.md (German).
  Off unless CLUSTER_PEER, CLUSTER_KEY and CLUSTER_VIP are set.
- CUPS writes printer changes to disk at once (DirtyCleanInterval 0); before,
  a crash within 30 seconds of a change could lose it.
- Backups also contain whether a printer is paused or rejects jobs.

## 0.2.5 – 2026-11-30

- Windows main script reads its printer list without Get-ItemPropertyValue,
  which PowerShell logs as an error (event 4100) when a value is missing:
  one registry key per printer under HKLM\SOFTWARE\SpoolCenter\Printers
  with the value "Entry". Printers installed by 0.2.4 are not in this list
  – remove them once so the script can install them again.

## 0.2.4 – 2026-11-30

- Windows main script recognises its own printers again: Windows replaces
  the comment of an IPP printer with data from the printer (the printer
  name), so the second run reported "does not belong to Spool Center", an
  address change was never applied and "remove printers no longer
  included" found nothing. The script now notes its printers in
  HKLM\SOFTWARE\SpoolCenter\Printers once Windows has created them.
  Printers installed by 0.2.2 or 0.2.3 are not in that list – remove them
  once so the script can install them again.
- Main script: an own printer that someone removed is installed again.

## 0.2.3 – 2026-11-29

- Windows scripts no longer use Select-Object -First: it ends the pipeline
  with an internal exception that PowerShell logs as an error (event 4100)
  although nothing failed.

## 0.2.2 – 2026-11-29

- Windows scripts leave no warnings in the PowerShell log (event 4104):
  printers are read, added and removed through the CIM classes Win32_Printer
  and MSFT_Printer (AddByAdaptivePort, the method behind Add-Printer -IppURL)
  instead of the printer cmdlets, whose generated module PowerShell logs as
  warnings every time it loads. The script checks that Windows really
  created the printer.
- Default printer script sets the printer through CIM instead of a COM
  object (COM is blocked in Constrained Language Mode) and reports when the
  printer does not exist.
- Main script: an error while removing a printer names the printer again
  (the log line was empty).

- README in German (README.de.md), linked from the English one.

## 0.2.1 – 2026-11-29

- First public release.
- Web interface in English and German.
- Printers: query by IP, driverless queues (IPP Everywhere), drivers by model
  (incl. HP hpcups), PostScript and raw; driver can be changed later.
- Sharing per queue with Bonjour/AirPrint, supply levels, jobs, log with CSV
  export, backup and restore.
- Windows deployment scripts for Group Policy and Intune, with templates.
- Local admin and optional Active Directory sign-in.
- Print log and jobs show the client's host name (DNS, or Bonjour for Macs
  and iPhones printing over link-local IPv6) instead of the raw address.
- Own logo and a print-shop look (IBM Plex, ink and paper colours).
- Browsers load changed styles and scripts right after an update (the asset
  links carry a content hash instead of a fixed version).
- Deployment page: a generated script no longer pushes the right column out
  of the window.
- Screenshots in the README, made reproducibly with simulated printers.
- Licensed under the GNU AGPL v3 or later; version, license and source link
  are shown in the interface.
