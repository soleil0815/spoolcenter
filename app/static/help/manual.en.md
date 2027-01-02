# Spool Center – Manual

## Overview

Spool Center is a print server based on CUPS with a web interface that is pleasant to use. You enter the address of a network printer, Spool Center reads the model, trays, duplex and supply levels by itself, shares the queue on the network and creates ready-made scripts that set the printers up on Windows computers. Macs, iPhones and iPads find shared printers by themselves via Bonjour/AirPrint.

This manual is available in the web interface under **Help** and as a PDF (button "PDF" on the help page). The interface is available in English and German; switch the language at the bottom of the sidebar.

![Printers with supply levels, sharing switch and the address for clients](img/printers-en.jpg)

**The pages at a glance:**

| Page | What for |
|---|---|
| Printers | create, change, share and test queues; supply levels and state |
| Jobs | hold, resume, redirect and cancel waiting and running print jobs |
| Log | who printed how many pages when, from which computer; export as CSV |
| Deployment | scripts for Windows (Group Policy, Intune) and notes for Mac/iPhone |
| Settings | address for clients, privacy, password, backup, redundancy, system information |
| Help | this manual |

## Installation

**Requirements:** a Linux server or NAS with Docker. Spool Center needs the host network (Bonjour and printer queries do not work otherwise). Ports **631** (printing) and **8631** (web interface) must be free; open TCP 631 and 8631 and UDP 5353 (Bonjour) in the firewall. Images exist for `linux/amd64` and `linux/arm64`.

**Resources** (measured in the automatic tests):

| | Needs |
|---|---|
| Memory | about 50 MB while running. Plan **256 MB**, better **512 MB**: converting large print jobs (Ghostscript) briefly needs considerably more. |
| Disk | image about **360 MB** (download about 120 MB). The data folder `./data` stays small – database, printer descriptions and logs together a few MB, with many jobs in the log some tens of MB (documents themselves are not kept after printing). Add room for waiting print jobs: keep **at least 1 GB free**, the diagnostics warn below that. |
| Processor | any 64-bit processor (x86-64 or ARM64); practically no load when idle. |

**CUPS on the server:** If CUPS is already installed, it has to go completely. On Debian/Ubuntu removing the package `cups` is not enough:

```sh
sudo apt remove cups-daemon cups-browsed
sudo systemctl disable --now cups.socket cups.service
```

**Bonjour on the server:** If the server already runs an `avahi-daemon` (many Linux desktops, Synology with Bonjour switched on), set `BONJOUR=host` in `.env` and remove the `#` in front of the line with `/run/dbus` in `docker-compose.yml`. Otherwise two Bonjour services compete. Better, if you can: switch the server's avahi off (`sudo systemctl disable --now avahi-daemon.socket avahi-daemon`) and keep `BONJOUR=true` – with the `/run/dbus` line, root in the container is also root on the server's system D-Bus, so a security hole in CUPS would reach the server.

**Install:** The server only needs `docker-compose.yml` and `.env`:

```sh
mkdir spoolcenter && cd spoolcenter
curl -fsSLO https://raw.githubusercontent.com/soleil0815/spoolcenter/main/docker-compose.yml
curl -fsSL -o .env https://raw.githubusercontent.com/soleil0815/spoolcenter/main/.env.example
docker compose up -d
docker compose logs spoolcenter | grep "setup code"
```

**First setup:** Open `https://SERVER-IP:8631` (`http://` leads there too; the browser warns once about the self-signed certificate, see *HTTPS certificate*), enter the setup code from the log and create the admin account. The code is also in `data/app/setup-code.txt` and stops working once the admin account exists. So nobody who happens to open the page first can make themselves admin.

**Updates:** `docker compose pull && docker compose up -d` – or automatically with Dockhand or Watchtower. Settings, printers and log stay in `./data`.

**Versions:** `latest` is the newest version with its newest security update (recommended). `0.3` stays on one minor version, `0.3.1` on exactly one release. On patch day (second Tuesday of the month) the newest release is rebuilt with current Debian and Python packages and published as `0.3.1-s1`, `-s2` … – only if something changed. Changes are listed in the file `CHANGELOG.md` in the project.

### With Podman, without root

Instead of Docker, Spool Center also runs with Podman under a normal user, as a systemd service (Quadlet). Root in the container is then only this user on the server. It needs Podman 4.4 or later; it is tested with Podman 5.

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

- **Port 631:** normal users may otherwise only open ports from 1024 on. The setting applies to all users of the server and to all ports from 631 on. If you do not want that, set `CUPS_PORT` to a port from 1024 on (e.g. 6310) and redirect 631 to it in the server's firewall, e.g. with nftables: `nft add rule ip nat prerouting tcp dport 631 redirect to :6310` (assuming a table `nat` with the chain `prerouting`; also for `ip6`). Both ports have to be open: Bonjour and the web interface then name 6310. Enter the same **printing port** in the Group Policy.
- **Settings:** in the file `spoolcenter.container` under `[Container]` as lines such as `Environment=TZ=Europe/Berlin`, with the same names as in `.env`. Then `systemctl --user daemon-reload` and `systemctl --user restart spoolcenter`.
- **Updates:** `podman auto-update`, or daily by itself with `systemctl --user enable --now podman-auto-update.timer`.
- **Redundancy** does not work this way: the shared address needs root on the server's network card. Use Docker for that.
- **Without the host network** (`-p 631:631 -p 8631:8631`), printing and the web interface work too, but Macs, iPhones and iPads do not find the printers by themselves.

## Adding printers

![Add printer – enter the address, Spool Center reads the rest](img/add-en.jpg)

1. Under **Printers**, click **Add printer**.
2. Enter the printer's IP address or name, e.g. `192.168.1.50` or `printer1.example.local`, and click **Query**.
3. Spool Center queries the printer via IPP and shows model, colour, duplex and paper sources. If it only answers on port 9100 (raw printing, e.g. a printer on a router), you pick a driver by model.
4. Enter the **display name** (what clients call the printer), the **queue name** (part of the address, no spaces) and the **location**, choose the defaults and click **Create**.

**Searching the network:** You do not know the address, or there are many printers? Let Spool Center search – in the same window under **Search the network**.

1. **Networks** already contains the network the server is in. For another subnet, e.g. one only for printers, enter it there: `192.168.20.0/24`, a range such as `192.168.20.10-50`, or several separated by commas.
2. Click **Search**. Printers appear as soon as they are found, with model, address and location. A usual network (`/24`) takes about a quarter of a minute.
3. Click **Select** at the printer you want, check the details, **Create**. Then you are back in the list and can take the next one.

- **Printers that are already set up** are skipped; the number is shown.
- **Only the printing ports are checked:** 631 (IPP) and 9100 (raw printing). Only if one of them is open does Spool Center ask the device for its model and location, by IPP or SNMP (usually community `public`, read only, see *Printer data and e-mail*). Nothing is ever sent to port 9100, so no paper comes out.
- **"Unknown device (port 9100 open)"** means: the device does not tell what it is. It may be a printer with SNMP switched off, but also a server with a monitoring program.
- **Other subnets:** router and firewall must let the server in: TCP 631 and 9100, for the model of older printers also UDP 161.
- **Limits:** at most 4096 addresses at once (a `/20`), only private networks and the server's own ones, IPv4 only. Printers in deep sleep or switched off are not found.

**Without a driver (IPP Everywhere):** Modern printers need no manufacturer driver. Spool Center then chooses "driverless" – the best choice when the printer supports it. Some printers only report the details needed for it with **AirPrint** switched on (e.g. smaller Lexmark models such as the MB2236adw; larger ones like the XC9235 also without). Spool Center checks this already when you click **Query**: only if it says "Driverless possible" there will it work when creating the queue; otherwise a **driver by model** is suggested right away. If you want it driverless all the same, switch AirPrint on in the printer's web interface – or choose the entry "…, driverless, cups-filters" under **Driver by model**, or **PostScript**, which almost all laser printers support (see **Experience with printer models**).

**Driver by model:** For older printers the installed drivers can be searched by model, including the HP driver hpcups for practically all HP printers. You can change the driver later without creating the queue again.

**Which driver?** Driverless is best when the printer fully supports it: it then reports its trays, duplex and paper sizes itself. Otherwise a driver by model. **PostScript** (generic) is the fallback: it knows no duplex unit and no trays – Windows offers no two-sided printing for such a printer.

**One queue per tray:** Defaults (tray, size, duplex, colour) apply per queue. The overview shows them with each printer under **Defaults** – so you see without editing whether a printer prints e.g. two-sided or black and white. If a value is set to "Printer default", what the driver specifies is shown. You can create several queues for one printer, e.g. "Kyocera tray 2 – colour – duplex" – with **More actions → Another queue for this device …**.

**Sharing:** The switch **Shared on the network** makes the queue visible to clients. Spool Center announces shared printers via Bonjour/AirPrint. Queues that are not shared accept no jobs from the network.

**Supply levels:** Toner, drum etc. appear as bars when the printer reports them via IPP. Spool Center queries them every five minutes (`POLL_INTERVAL` in `.env`). After a toner change it can therefore take up to five minutes; **More actions → Query supply levels now** does it at once. **Read printer again …** is not needed for that.

**AD groups:** When adding a printer and under **Edit …**, a printer can get AD groups. Empty means: the printer is for all computers. Otherwise the scripts under **Deployment** only set it up on computers that are in one of these groups – see *Deploying printers by AD group*. The Group Policy agent only uses them with **Assignment from Spool Center** switched on in the GPO; otherwise the list in the GPO counts (see *Deployment by Group Policy*). With a service account set up (*Active Directory*), you pick the groups from the directory instead of typing them.

**Search and view:** Above the overview there is a search field. It searches name, queue, model, driver, location, address and AD groups; with several words, all must match. Next to it you switch between **Cards** and the compact **List** (one line per printer, with the sharing switch and the menu); the browser remembers the choice. Without a choice of your own, Spool Center shows cards for up to five printers and the list from six on. Beyond 48 cards or 100 lines, the overview has pages.

**Printer model:** Shown for every printer in the overview. Spool Center asks the printer for it; if it does not tell (e.g. older devices on port 9100), the name is taken from the driver by model. If neither fits, enter the model yourself under **Edit …** – an empty field means automatic again. **Read printer again …** replaces your entry if the device tells its model.

**More actions** per printer: **Edit …** (display name, queue name, printer model, location, AD groups, defaults, driver), **Print test page**, **Pause** and **Resume**, **Stop accepting jobs**, **Query supply levels now**, **Read printer again …**, move or cancel all jobs, **Delete …**. If a printer's name changes, the Windows script sets it up under the new name on its next run.

**Printer swapped:** If a new device gets the old one's address (other model, more trays …), choose **More actions → Read printer again …**. Driverless queues ask the device again, the others get a fresh description from their driver; defaults that still exist are kept. Then create the Windows scripts anew and deploy them: on their next run they set exactly this printer up once more on the computers, so that Windows knows the new trays and options – settings users made for this printer are reset. The same happens when you change a printer's driver.

**Changing the queue name:** CUPS cannot rename queues. Spool Center therefore creates the queue under the new name with the same address, printer description and all defaults, moves waiting jobs over, keeps "paused" and "not accepting jobs" and removes the old one. Templates are updated. Because the address `…/printers/NAME` changes, create the Windows scripts anew – they switch the printer on their next run. Macs and computers where the printer was added by hand add it again.

## Setting up the clients

| Client | How |
|---|---|
| Windows 10/11 | script from **Deployment** (Group Policy, Intune) or by hand: *Add a printer → "Select a shared printer by name"* with the address shown, `http://server:631/printers/NAME` |
| macOS, iPhone, iPad | find shared printers by themselves (Bonjour/AirPrint, same subnet) – Macs also via **script** from **Deployment** (see *Deployment for the Mac*) |
| Linux | via Bonjour or with `ipp://server:631/printers/NAME` |

The address for clients is shown with each printer and can be copied. Bonjour only reaches as far as the subnet. In other VLANs or the guest Wi-Fi, add the printers by their address.

## Experience with printer models

What showed up with real devices – only what was tested. Other models of the same makers often behave similarly, but not necessarily the same.

### Lexmark XC9235 (colour laser)

**Driverless**, also with AirPrint switched off on the printer. The printer reports trays, duplex, paper sizes and colour itself.

### Lexmark MB2236adw (black-and-white multifunction device)

- **Driverless** only works with AirPrint switched on on the printer. Without it, Spool Center suggests the driver by model when querying.
- With AirPrint off: **driver by model**, search "MB2236", entry **"Lexmark MB2236adw, driverless, cups-filters"**. This gives duplex on Windows and on the Mac.
- **PostScript** (generic) prints as well, but only one-sided and without tray selection.

### HP LaserJet 1320 on a router (Fritzbox, port 9100)

- The printer cannot do IPP. Connection **Socket** (port 9100), plus **driver by model**: search "1320", entry **"HP LaserJet 1320 Series, hpcups"**. Windows then offers two-sided printing (long and short edge).
- **Mac:** Added via Bonjour, the Mac uses the generic PostScript driver. Then switch on the **duplex unit** once under *System Settings → Printers & Scanners → printer → Options & Supplies → Options*; afterwards "Two-Sided" appears in the print dialog. Alternatively add it in the **IP** tab: address of the Spool Center server, protocol **AirPrint**, queue `printers/NAME`. The Mac then takes over the driver from Spool Center and duplex is there right away. The easiest way is the **Mac script** from *Deployment*.
- **iPhone and iPad** print via AirPrint through Spool Center, although the printer itself cannot do AirPrint.

### AirPrint and IPP with other manufacturers

Unlike the sections above, this comes from the manufacturers' documents and has not been tried out (as of December 2026).

If the printers should not announce themselves on the network, one thing matters most: **IPP stays on.** Spool Center uses it for driverless printing and for supply levels. The announcement is made by Bonjour (mDNS), which may be off.

| Manufacturer | What you find in the printer's web interface |
|---|---|
| Lexmark | According to the manufacturer, AirPrint is off as soon as IPP (port 631) or mDNS (port 5353) is off. So switch off mDNS only, never IPP. |
| Xerox | As with Lexmark: AirPrint ends when IPP or Bonjour is off. Switch off Bonjour only. |
| Canon (imageRUNNER and similar) | Separate switches: **Use AirPrint**, and **Use IPP** in the IPP print settings. |
| Epson | Separate switches: **Enable AirPrint**, and **Enable IPP** among the protocols. |
| HP | Depending on the model, separate entries for AirPrint, Bonjour, IPP and IPPS. |
| Konica Minolta | Own settings for IPP, for accepting IPP jobs and for Bonjour. |

Names and menus differ by model and firmware. Manufacturers do not describe which details a printer still reports with AirPrint off. So change the setting, then click **Query** in Spool Center. If it says **Driverless possible**, all is well. Otherwise switch AirPrint on again or take the suggested driver.

### In general

- **Driver list:** Entries with "driverless" are made by Spool Center from what the printer reports – nothing is downloaded. They therefore appear **only while the printer is switched on and reachable**. Once saved, the description stays in the queue and the printer may be off. Fixed drivers such as hpcups or PostScript are always listed. Manufacturers' own Linux drivers (e.g. Lexmark's) are deliberately not in the image – they would make it much larger.
- **Driver changed:** Generate the Windows scripts again and run them. They set the printer up again on the computers themselves; nothing needs to be deleted. Exception: printers added by hand (*Add printer* or `Add-Printer`) are not touched by the script – remove them first.
- **Mac after a driver change:** The Mac remembers the old setup. Delete the printer in System Settings and add it again.
- **Windows says "The printer already exists"** although it does not: the queue's device ID lacked manufacturer and model (affected the generic PostScript driver). Since version 0.7.1 Spool Center adds them itself.

## Jobs

The page **Jobs** shows all waiting and running print jobs and refreshes every five seconds. Per job: **Hold**, **Resume**, **Redirect …** (to another printer, e.g. when one is jammed) and **Cancel**.

## Log

![Log – who printed how many pages when, from which computer](img/log-en.jpg)

The **Log** shows completed jobs: time, user, computer (name via DNS or Bonjour), printer and pages. The search field filters by user, printer or computer; **As CSV** exports the whole log for a spreadsheet.

**Retention:** `JOB_HISTORY` in `.env` (default `30d`, 30 days).

**Privacy:** Document names are hidden by default, because they can contain personal data. This can be changed under **Settings → General**.

## Deployment for Windows

![Deployment – tick printers, get a script for Group Policy or Intune](img/deploy-en.jpg)

Group Policy printer deployment does not know IPP printers. Spool Center therefore creates PowerShell scripts:

1. Under **Deployment → Windows: script**, tick the printers, optionally choose a **default printer** and, under **More options**, switch on **Remove printers that are no longer included**.
2. Click **Generate script** and download it.
3. **Main script (computer):** as a *computer startup script* in Group Policy (runs as SYSTEM) or as an Intune platform script in the system context – not as a logon script, it needs administrator rights.
4. **Default printer (user):** On Windows the default printer is a per-user setting. This second, small script belongs in the user configuration as a logon script. The printer must have been set up by the main script first.

**Encrypted (IPPS):** Off by default – the computers then print via `http://server:631/…`, unencrypted within your own network. Switched on, they print via `https://server:631/…`. That needs an **own certificate** on the server that the computers trust, e.g. from your own certificate authority distributed by Group Policy (see *HTTPS certificate*); with the self-signed one Windows usually does not print. Changing the setting changes the address: the new script then sets the printers up once more.

**Templates:** Selections can be saved under a name ("Administration", "Lab" …) and loaded, changed or deleted later.

**What the main script does:** It sets the printers up for the whole computer as IPP printers with the built-in IPP class driver. It may run at every start: what exists stays unchanged – including settings users made themselves. A printer is only set up anew if its address changed or it was read again or got another driver on the server; a printer of its own that someone removed is set up again.

**Recognising its own printers:** The script remembers "its" printers in the registry under `HKLM\SOFTWARE\SpoolCenter\Printers\<name>` (value `Entry` = identifier, address and – after reading it again – the printer's version). It never touches other printers with the same name, and "Remove printers that are no longer included" only removes Spool Center printers of this server.

**Log on the client:** `%ProgramData%\SpoolCenter\deployment.log` (`verteilung.log` for scripts created in German).

**Hardened PowerShell:** The scripts use no printer cmdlets, no COM objects and no .NET calls – except `[adsisearcher]` for the AD groups, which is allowed in *Constrained Language Mode* too (e.g. under AppLocker or App Control). They read, create and remove printers through the CIM classes `Win32_Printer` and `MSFT_Printer` and so leave no warnings (event 4104) in the PowerShell log. With the execution policy `AllSigned`, sign the scripts with your own code signing certificate. Scripts are created in the language of the web interface and saved as UTF-8 with BOM, so that Windows PowerShell 5.1 reads non-ASCII characters correctly.

## Deployment for the Mac

Under **Deployment → Mac: script** everything works as for Windows: load a template or tick printers, optionally **default printer**, **Remove printers that are no longer included** and **Encrypted (IPPS)**, then **Generate script** and download it (`spoolcenter-NAME.sh`). Templates are shared by Windows and Mac.

- **Running it:** in Terminal `sudo sh spoolcenter-NAME.sh` – or as a script in your MDM solution (Jamf, Intune, Mosyle …), where it runs as root. It is written in POSIX sh and runs on every macOS.
- **What it does:** It sets the printers up for all users of the Mac, with `lpadmin -m everywhere`. The Mac asks the queue in Spool Center what it can – duplex, trays, paper sizes – just like adding it in the IP tab with AirPrint. So a printer with a driver by model (e.g. the HP LaserJet 1320) also gets two-sided printing on the Mac, without the detour via the generic PostScript driver.
- **Any number of times:** Existing printers stay. A printer is set up again when its address changes or it was read again or got another driver on the server; a removed printer comes back.
- **Recognising its own printers:** The printers are called `SpoolCenter-QUEUE` internally; the script remembers its own under `/Library/Application Support/SpoolCenter/printers`. It never touches other printers, and "Remove printers that are no longer included" only removes Spool Center printers of this server.
- **Default printer:** is set for the whole Mac. If the Mac is set to **Last Printer Used** under *System Settings → Printers & Scanners → Default printer*, it would ignore the default printer; the script therefore switches this setting off. It does so only once per user and default printer: whoever chooses something else afterwards keeps that choice. Open programs and System Settings may show the change only after they are restarted.
- **Log:** `/Library/Logs/SpoolCenter/deployment.log` (`verteilung.log` for scripts generated in German).
- **iPhone and iPad** need none of this: they find shared printers via AirPrint by themselves.

## Deploying printers by AD group

With many printers, nobody wants to maintain a script and a Group Policy for every department. So **one** script can contain all printers, and every computer only takes the ones meant for it – like the item-level targeting of Group Policy Preferences, which does not exist for IPP printers.

1. **Create groups:** security groups for computers in Active Directory, e.g. one per department (`GG-Print-Lab`) or one per printer following your naming scheme (`G93DD001`). The computers – not the users – become members; nested groups count.
2. **Enter them at the printer:** under **Edit …** in the field **AD groups**, several separated by commas. Meant is the group name without domain (*pre-Windows 2000 name*). Left empty, the printer is for all computers.
3. **One script for all:** under **Deployment**, tick all printers (the box in the table head ticks all printers shown at once; the filter field narrows the list down first), generate the script and use it in **one** Group Policy, e.g. linked to the domain or the computer OU – without security filtering. From then on, group membership alone decides who gets which printers.

**What the script does on every run:**

- It asks the domain controller which groups the **computer account** is in, nested ones included. As it asks anew each time, a change of membership needs no restart first – the next run is enough.
- Printers without AD groups go to every computer. Printers with AD groups only to a computer that is in at least one of them (case does not matter).
- If the computer is in none of the groups any more, the script removes the printer – but only a printer it set up itself.
- **No domain controller reachable** (e.g. a laptop whose VPN is not up yet): the script takes the groups of the last successful run (stored under `HKLM\SOFTWARE\SpoolCenter`, value `ComputerGroups`, or on the Mac in `/Library/Application Support/SpoolCenter/computer-groups`) and **removes nothing** because of groups. If there was no successful run yet, it only sets up the printers without AD groups for now.
- The primary group of the computer account (*Domain Computers*) does not count. For "all computers", just leave the field empty.

**Computers outside the domain** (Entra ID / Intune only, Macs with MDM only) have no AD groups. So they only get the printers without AD groups – no device ever gets all printers by accident. If you deploy there with your own groups in Intune or your MDM solution, switch on **Computers outside the domain get all printers** under Deployment and assign the script there only to the right devices, e.g. one script per printer or department. The setting is saved with the template.

**Macs in the domain:** A Mac bound to Active Directory reads the groups of its computer account with `dscl` (via `memberOf`, nested groups included) and otherwise behaves exactly like Windows.

**Test first:** Both scripts have a check mode that changes nothing and needs no administrator rights. It shows the computer's groups and what the script would do:

```sh
powershell -File spoolcenter-NAME.ps1 -Check        # Windows (a downloaded file may first need Unblock-File)
sh spoolcenter-NAME.sh --check                      # Mac
```

**Notes:** On Windows, the script looks for the groups in the computer's domain; groups from other domains of a forest do not count. The **default printer** should be one that all recipients of the script get – otherwise the user script reports it missing on computers without it. The log on the client says for every printer whether it is assigned ("NOT ASSIGNED: … (AD groups: …)").

## Deployment by Group Policy

Like the printer deployment of Group Policy Preferences used to be, just for IPP printers: you download an administrative template (ADMX) and a fixed **agent** **once**. After that you only maintain printers in Spool Center and assignments in Group Policy – no script has to be created or distributed again when printers are added or removed.

![Deployment → Windows: Group Policy – template and agent, queue names for the GPO](img/gpo-page-en.jpg)

**Set up once:**

1. Under **Deployment → Windows: Group Policy**, download **Template and agent (ZIP)** (or from the release page on GitHub). The template always holds English and German; Group Policy Management shows the language of each admin. The ZIP from Spool Center comes in the language of the web interface – only the agent's messages and the readme depend on it.
2. Copy the folder `PolicyDefinitions` from the ZIP, with both language folders (`en-US`, `de-DE`), into the central store of the domain: `\\company.local\SYSVOL\company.local\Policies\PolicyDefinitions`.
3. Put `spoolcenter-agent.ps1` on a share all computers may read, e.g. `\\company.local\NETLOGON\SpoolCenter\spoolcenter-agent.ps1`.
4. Have a GPO that applies to the computers start the agent – **always under Computer Configuration and as SYSTEM**, never as a logon script. For computers that are always on site the **startup script** is enough; for laptops with VPN use the **immediate task**. Both in the same GPO do no harm. How exactly is described below under *Starting the agent*.
5. **Computer Configuration → Policies → Administrative Templates → Spool Center → Spool Center server**: enable it and enter the address the computers print to – preferably the full name (`print.company.local`), with redundancy the shared name. If you print encrypted, the name must match the certificate.

**Assigning printers** – **Spool Center → Printers**: on the left the **queue name** (listed in the table under Deployment), on the right **AD groups**, separated by commas. A computer gets the printer if its computer account is in one of the groups, nested groups included. Right side empty: every computer this GPO applies to gets the printer – who that is, you decide by linking the GPO (OU, security filtering). **Only this list counts;** the AD groups entered at the printers in Spool Center play no part in it. The lists of several GPOs **add up** – one GPO per department, client or admin is fine. If the same queue is in two GPOs, the one applied last wins.

**Either – or: where the assignment is kept.** Which AD group gets which printer, you maintain in **one** place. In short:

- **Box unticked** (default, recommended): in the GPO under **Printers** you enter which printer goes to which AD group. The field **AD groups** at the printer in Spool Center then **does not matter** for Group Policy – leave it empty or fill it in, the agent does not look at it. (It only counts for the scripts under *Deployment for Windows* and *for the Mac*.)
- **Box ticked:** you enter the AD groups at the printer in Spool Center and leave the list **Printers** in the GPO empty. Whatever is in the list anyway is not used.

Compared:

| | List in the GPO (recommended) | Assignment from Spool Center |
|---|---|---|
| How | **Printers**: queue → AD groups | In **Spool Center server**, tick **Assignment from Spool Center instead of the list "Printers"**; the groups are set at the printer in Spool Center (**Edit …**) |
| Which printers | Only those in the list | Every printer shared in Spool Center |
| Without AD group | Every computer of the GPO | Every computer of the GPO – also a newly shared printer nobody has given a group yet |
| Good for | Group Policy admins, several GPOs per department or client | Keeping everything in Spool Center, also for the script from *Deployment for Windows* |

With the box ticked, the list is **not** used (the agent's log says so); with it unticked, the AD groups from Spool Center are not used. **All printers to all computers:** a list with all queues and an empty right side – or tick the box and set no AD groups in Spool Center.

**Default printer:** **User Configuration → … → Spool Center → Default printer**: the queue name. It is set at every sign-in, and from agent version 4 on also right after the agent has set up a printer – handy e.g. at a doctor's desk with a laser, a dot-matrix and a label printer. The printer must be assigned to the computer.

**What the agent does:**

- On its first run it copies itself to `%ProgramFiles%\Spool Center` (only administrators may write there) and creates two scheduled tasks under **Task Scheduler → Spool Center**: **Printers** runs as SYSTEM at start-up and then every 30 minutes (adjustable under **Interval**), **Default printer** at every sign-in in the user's context. A new agent version on the share is taken over by itself at the next run from the GPO (startup script or immediate task).
- On every run it reads the policy, fetches the shared printers from Spool Center (`http://SERVER:8631/deploy/printers.json`: display name, location, version, AD groups) and asks for the AD groups of the computer account. What is assigned, it sets up; what it set up itself and is no longer assigned, it removes. A computer you add to a group or take out of one gets or loses the printer at the latest after the next Group Policy refresh plus the interval – without a restart.
- **Without a policy nothing happens;** if the GPO is removed, it removes its printers. Without a domain controller (e.g. VPN not up yet) it takes the last known groups and removes nothing because of groups. If Spool Center cannot be reached, it takes the list it fetched last and removes nothing the server would have to confirm.
- Printers already set up by the script from *Deployment for Windows* are **taken over**; other printers with the same name are never touched.
- Log: `%SystemRoot%\Logs\SpoolCenter\agent.log`. Test without changes, in a PowerShell as administrator: `powershell -ExecutionPolicy Bypass -File \\company.local\NETLOGON\SpoolCenter\spoolcenter-agent.ps1 -Check` – shows the policy, the printers on the server, the computer's AD groups and what it would do. Run it for real right away: in Task Scheduler under **Spool Center**, right-click the task **Printers** → **Run**. Remove everything again (the agent's printers, tasks, files): `-Uninstall` as administrator.

**More settings in Spool Center server:** **Print port** (usually 631), **Encrypted (IPPS)** – needs a certificate the computers trust; from version 4 on the agent checks that before switching and otherwise leaves the old printer in place –, **Address of the printer list** if Spool Center cannot be reached at `http://SERVER:8631` (e.g. behind a reverse proxy).

**The printer list** can be fetched without signing in and also over plain HTTP, so the computers can read it with a self-signed certificate too. It only holds shared printers – the same ones CUPS shows in the network anyway – and their AD groups. The agent builds a printer's address from the policy, so the list cannot redirect it to another server. Over such a plain connection Spool Center answers nothing else.

**Notes:** The agent only uses what is allowed in Constrained Language Mode as well (AppLocker, App Control). With the execution policy `AllSigned`, sign the agent with your own code signing certificate. Do check once in your own domain whether Windows removes values of a list that adds up when a GPO no longer applies (`gpupdate /force`, then `-Check`).

### Starting the agent

**Startup script** (computers on site): **Computer Configuration → Policies → Windows Settings → Scripts → Startup**, tab **PowerShell Scripts**, **Add** and the path from step 3. It runs at start-up as SYSTEM – but only if the computer reaches the domain by then.

**Immediate task** (laptops, VPN): at start-up the VPN is usually not up yet, so the startup script does not run. Group Policy preferences, however, are also applied at the background refresh (about every 90 minutes), so also once the VPN is up. **Computer Configuration → Preferences → Control Panel Settings → Scheduled Tasks**, **New → Immediate Task (At least Windows 7)**:

| Tab | Setting |
|---|---|
| General | **Action:** Update. **Name:** e.g. `Spool Center`. **User account:** via **Change User or Group** enter `SYSTEM`, so that `NT AUTHORITY\SYSTEM` is shown – not `%LogonDomain%\%LogonUser%`, otherwise the agent runs as the signed-in user and may not set anything up. Tick **Run with highest privileges**. **Configure for:** Windows 7 or later. |
| Actions | **New → Start a program.** Program: `powershell.exe`. Arguments: `-NoProfile -ExecutionPolicy Bypass -File "\\company.local\NETLOGON\SpoolCenter\spoolcenter-agent.ps1"` |
| Conditions | Switch off **Start the task only if the computer is on AC power** – otherwise it does not run on laptops on battery. The idle conditions stay off. |
| Settings | Keep the defaults. |
| Common | Do *not* tick **Apply once and do not reapply**. Then the agent runs at every Group Policy refresh and so also takes over a new agent version from the share. |

Once the agent has run, it creates its own task (every 30 minutes) and keeps working even when the computer cannot reach the domain. `-ExecutionPolicy Bypass` is needed because Windows clients do not start unsigned scripts otherwise. If a Group Policy sets the execution policy (e.g. `AllSigned`), that still applies – then sign the agent.

**Check:** `gpupdate /force`, then look in Task Scheduler whether the task **Printers** exists under **Spool Center**, and look at the log. If no printer arrives, start the agent with `-Check` (see above).

### Windows servers and Windows 10

The agent sets up printers on Windows servers, too. Which Windows versions are tested:

| Windows | Status |
|---|---|
| Windows 11, Windows Server 2025 and 2022 | **Tested:** set up, print, change the address, remove – the servers automatically with every change, Windows 11 by hand |
| Windows 10 version 21H2 and later, also LTSC 2021 | **Tested by hand** (LTSC 2021 with current Windows updates): set up, two-sided printing is offered |
| Older, e.g. Windows Server 2019 and Windows 10 LTSC 2019 | **Not supported.** The agent still tries an older way, see below |

Before deploying to many computers, try the agent on one computer per Windows version.

- **Windows Server 2022, Windows 10:** use agent version 6 or newer. Older versions report an error there, because Windows first gives the printer a name of its own. Normally no additional features are needed. If the server has a second, newer package of the "Microsoft IPP Class Driver", Windows cannot finish setting up the printer itself (event 215 with `0x80070002`); the agent then uses the driver that is already installed. That takes almost a minute for the first printer, then a few seconds.
- **Windows 10 without current updates:** an old state does not know the normal way yet. The agent then sets the printers up over the older internet port, without two-sided printing, and writes a note to the log. After the Windows updates it switches them itself from version 7 on (`SWITCHED` in the log). The previous printer stays until the new one is there.
- **Windows Server 2019:** this system cannot set up a printer by its IPP address. There the agent tries the older internet port of Windows and writes a note to the log. This needs the Internet Printing Client, in a PowerShell as administrator:

```
Install-WindowsFeature Internet-Print-Client        # then restart the server
```

  This way Windows does not read what the printer can do: two-sided printing is usually missing. It has not been tested on Server 2019 itself, so try it with one printer first. On newer systems it is only the last resort. There the agent tries the normal way once after every Windows update by itself. To do it at once, delete the printer in Settings and start the agent.
- **Domain controllers:** better leave the service **Print Spooler** switched off there for security reasons and do not deploy printers.

**Good to know:** before the agent removes or renews a printer, it briefly restarts the service **Print Spooler**. Without that, Windows keeps remains and then refuses to set the printer up again. It first waits up to 30 seconds for running print jobs. In normal operation, when nothing changes, it restarts nothing.

### Computers in Entra ID only (Intune, no Active Directory)

- **Hybrid** – the computers are in Active Directory **and** in Entra ID: everything works as described above, with GPO and NETLOGON.
- **Entra ID only:** there are no Group Policies, no SYSVOL and no NETLOGON. The simple way is the **script** under **Deployment → Windows: script** as an Intune platform script (see *Deployment for Windows*).

The agent should be usable through Intune as well. **This way has not been tested yet** – please try it on a single computer first:

1. Import the template into Intune: **Devices → Configuration → Import ADMX**, `SpoolCenter.admx` with `SpoolCenter.adml` from the folder `en-US`. Then create a profile with the template and fill in **Spool Center server** and **Printers**.
2. Assign `spoolcenter-agent.ps1` as a platform script: *Run this script using the logged on credentials* = **No** (it then runs as SYSTEM), *Run script in 64 bit PowerShell host* = **Yes**. It runs once, installs itself and creates its own task; from then on the agent runs by itself. Upload a new agent version to Intune as a changed script.
3. Leave the right side of the list **Printers** **empty**: these computers have no AD groups and do not get printers with an AD group. Who gets which printer, you decide by assigning the profile to groups in Entra ID.

Do not start the script from a share: running as SYSTEM, a computer that is only in Entra ID usually cannot reach it. The server with Spool Center need not be in Entra ID – the computers only have to reach it in the network or via VPN (ports 631 and 8631).

## Settings

The settings are divided into tabs: **General**, **Sign-in and API** (admin password, OpenID Connect, API tokens), **Active Directory**, **HTTPS certificate**, **Redundancy**, **Monitoring** (SNMP and e-mail), **Data protection** and **Backup and diagnostics**. The first three of the following points are under **General**.

**Server address for clients:** host name or IP under which Windows computers and Macs reach this server. It is used in the printer addresses and in the Windows and Mac scripts. Empty means: the address from the browser – or, with redundancy, the shared address.

**Hide document names in jobs and log:** hides document names in jobs and log (default: on).

**Only encrypted printing (IPPS):** switched on, all printer addresses start with `https://` and the printing port 631 refuses everything unencrypted. Switched off, they start with `http://`; printing encrypted is then allowed but not required. **New installations** switch it on by themselves as soon as an own certificate is stored. **Existing installations** stay as they were after the update. Do it in this order: first store an own certificate the computers trust (*HTTPS certificate*); Spool Center then offers to switch over right away. With the self-signed certificate, Windows computers cannot print encrypted. Computers with the Group Policy agent from version 4 on switch over by themselves at their next run; until then they do not print. Best leave **Encrypted (IPPS)** in the policy off, then only this switch decides; if it is on there, the agent always uses `https://`. Agents before version 4 need the setting in the policy. Also create and distribute the scripts for Windows and Mac again. iPhones, iPads and Macs that found the printer via Bonjour print encrypted anyway.

**New version:** once a day, Spool Center looks at GitHub whether there is a newer version – handy if you entered a fixed version instead of `latest`. If there is one, the notice appears at the bottom of the side bar next to the version number and leads to the changes; if there was a security update since your version, it is red. Under **Settings → General → System** you see when it was last checked, and **Check now** looks right away. You update yourself: with a fixed version, first enter the new number in `docker-compose.yml`, then run `docker compose pull && docker compose up -d`. Nothing about your server is sent; GitHub only sees its internet address. If the server may not access the internet, there is simply no notice.

**Local admin password:** The local admin account always exists, also with Active Directory – as emergency access. After a password change, all other sessions are signed out.

**What's new:** after an update, Spool Center shows every admin once what has changed and what has to be done. Later this is under **What's new** next to the version number at the bottom left.

**HTTPS certificate:** see below. **Backup** and **Redundancy** have chapters of their own. Under **System** you find version, ports, polling interval and the state of Active Directory.

**Settings in `.env`:** What concerns the start of the container is in `.env`. All values with explanations are in `.env.example`; after a change run `docker compose up -d`.

| Variable | Default | Meaning |
|---|---|---|
| `WEB_PORT` | 8631 | port of the web interface |
| `CUPS_PORT` | 631 | printing port for clients |
| `BONJOUR` | true | `true` (own avahi), `host` (the server's avahi) or `false` |
| `ALLOW_FROM` | all | who may print, e.g. `192.168.10.0/24` |
| `JOB_HISTORY` | 30d | how long the log is kept |
| `PAPER_SIZE` | a4 | default paper for new queues (`a4`, `letter`, empty) |
| `POLL_INTERVAL` | 300 | supply level query in seconds |
| `WEB_HTTPS` | true | HTTPS on the web port; `false` only behind a reverse proxy that does TLS |
| `TRUST_PROXY` | false | set to `true` behind a reverse proxy |
| `CONFIG_FILE` | empty | configuration file, see *Setting up from a file* |
| `LDAP_*` | empty | Active Directory, see below |

## HTTPS certificate

The web interface runs on port 8631 with HTTPS. Whoever types `http://` is redirected to `https://` on the same port. You need no reverse proxy for it.

**Self-signed:** Until you store an own certificate, Spool Center makes one itself – for the server's name and addresses – and renews it when the container starts and less than 30 days are left (it is valid for 825 days, so any restart within two years is enough). The browser warns about it once; then you can confirm the exception.

**Own certificate:** Under **Settings → HTTPS certificate** choose

- the **certificate** as PEM or DER (`.pem`, `.crt`, `.cer`; intermediate certificates may follow in the same file) and the **private key** (`.key`, `.pem`), or
- a **`.pfx`/`.p12` file** containing both (as e.g. a Windows certificate authority exports it).

If the key or the `.pfx` file is protected by a **password**, enter it as well; it is not stored. Spool Center checks that key and certificate belong together and that the certificate is still valid, and uses it at once – without a restart. The card shows which names it is valid for, who issued it, until when it is valid (red from 30 days before expiry) and the SHA-256 fingerprint. **Back to self-signed** removes the own certificate again.

The certificate should contain all names and addresses the interface is opened with (e.g. `printserver.example.local` and the IP address). Spool Center does not renew an own certificate – store a new one in time.

**For printing too:** An own certificate also serves encrypted printing (`ipps`, `https://`) on the printing port 631 – no second certificate is needed. The start script hands it to CUPS within a few seconds, under every name CUPS looks for (host name, the names in the certificate, the names of the own addresses); the container log says "Printing (ipps): own certificate used for …". Without an own certificate, printing uses a self-signed one that stays the same across restarts and updates. Clients only print encrypted when that is switched on under **Deployment**.

### One certificate for both servers (redundancy)

Each server has its own certificate; it is **not copied**. The simplest way is **one** certificate that you store on both servers:

1. **Names in DNS:** Each server has its name, and the shared address gets one of its own – in the example `print1.example.local` → `192.168.0.247`, `print2.example.local` → `192.168.0.249` and `print.example.local` → `192.168.0.250`, the shared address.
2. **Issue the certificate:** In your certificate authority, issue a certificate with all three names as **alternative names** (SAN, *Subject Alternative Name*), best also with the three IP addresses. A certificate may contain any number of names; the browser only checks whether the name from the address bar is among them.
3. **Store it on both servers:** the same certificate with its key under **Settings → HTTPS certificate** – on the passive server just like on the active one, it is not mirrored.
4. **Point the clients to the name:** Enter the shared name (`print.example.local`) under **Settings → General → Server address for clients** and create the scripts under **Deployment** again. Otherwise they would contain the IP of the shared address – that works too, but for encrypted printing the IP must then be in the certificate.

**Where you end up is decided by the address, not by the certificate:** `print1` and `print2` always lead to exactly that server, `print.example.local` to the one that is active right now – after a switch-over automatically to the other one. As both have the same certificate, it fits in every case and the browser does not warn.

**Changing the certificate while running:** The pairing stays. The two servers talk to each other over HTTPS, but without checking the partner's certificate (plain HTTP if the partner runs with `WEB_HTTPS=false`); what protects the configuration is the signature with the pairing key, not TLS. So you can switch one server after the other from self-signed to your own certificate without pairing again.

**Behind a reverse proxy** that does TLS itself: set `WEB_HTTPS=false` and `TRUST_PROXY=true` in `.env` and open port 8631 in the firewall for the proxy only.

Certificate and key are in `data/app/tls` (readable only by Spool Center).

## Active Directory

Connecting Active Directory is optional – without it you sign in with the local admin, and everything else works the same. With it

- the members of an **admin group** sign in with their Windows account (nested groups count; the local admin stays as an emergency login),
- the **AD groups** of a printer can be picked from the directory instead of typed – this needs a **service account**.

Everything is set up under **Settings → Active Directory**:

- **Domain controllers:** names (or addresses), several separated by commas; the first one that answers is used.
- **Connection** – always encrypted, passwords never cross the network in clear text: **LDAPS (port 636)** or **StartTLS (port 389)** – the domain controllers need a certificate for it (see *Certificate of the domain controllers* below); the check can be switched off, but is then no longer protected against a wrong server. Or **Kerberos (port 389, no certificate)** for domains whose domain controllers have no certificate: like on Windows, the connection is signed and sealed with Kerberos (at least 56-bit encryption, usually 256). Requirements: the **full names** of the domain controllers (`dc1.company.local`, no IP addresses), the **domain**, ports 88 (Kerberos) and 389 reachable, and the server's clock may differ by at most 5 minutes.
- **Domain** and **base DN** (empty: made from the domain, `DC=company,DC=local`).
- **Service account** and **password:** an ordinary domain account without special rights that only reads, e.g. `svc-spoolcenter`. The password is never shown again; leaving it empty keeps the stored one.
- **Admin group** (optional): name or DN. Empty: no sign-in with AD accounts.

**Certificate of the domain controllers** (LDAPS, StartTLS): if it comes from your own certificate authority, there are two ways:

- **Fetch from the domain controller:** Spool Center connects to the domain controllers in the form and shows which certificate it would trust – issued to, issued by, valid until and the fingerprints (SHA-256 and SHA-1; Windows shows SHA-1 as *Thumbprint*). If the domain controllers present their certificate authority, or its address is in the certificate, the **certificate authority** is offered; that stays valid after a renewal. Otherwise – e.g. with Samba – the **domain controllers' own certificates** are offered; after a renewal, simply fetch again. Spool Center checks the offer beforehand with a real test connection to every domain controller and warns if a domain controller is not in its certificate under the name entered. The addresses in the form need not be saved yet.
- **Certificate of your CA …:** store the certificate of the certificate authority as a file (PEM).

**Compare the fingerprint before "Trust"**, e.g. on a domain controller in `certlm.msc` (Personal or Trusted Root Certification Authorities → certificate → Details → Thumbprint): otherwise someone in the network could pretend to be a domain controller.

**Test connection** signs in with the service account and looks for the domain and the admin group.

**OUs with printer groups:** With **Choose OUs …** you tick, in the tree of the domain, the OUs that hold your printer groups – one for all, or several, e.g. when every admin or client has their own OU. The chosen OUs are searched with everything below; with none chosen, the whole domain. At the printer under **Edit …** there is then a search field with suggestions instead of the text field; a group that is not found can still be added with Enter and is marked.

**Redundancy:** the settings go to the passive server as well; the service account's password is encrypted with the pairing key on the way. It is not in the backup file.

**Alternatively in `.env`** (as before version 0.13): if `LDAP_URL` is set there, `.env` counts and the web interface only shows the values.

```env
LDAP_URL=ldaps://dc1.company.local
LDAP_DOMAIN=company.local
LDAP_BASE_DN=DC=company,DC=local
LDAP_ADMIN_GROUP=CN=Print Admins,OU=Groups,DC=company,DC=local
LDAP_BIND_USER=svc-spoolcenter
LDAP_BIND_PASSWORD=…
```

Without a certificate: `LDAP_URL=ldap://dc1.company.local` and `LDAP_KERBEROS=true`. With StartTLS: `LDAP_STARTTLS=true`. Own certificate authority: put the CA file under `data/` and set `LDAP_CA_FILE=/data/company-ca.pem`. Spool Center refuses plain `ldap://` without StartTLS or Kerberos.

## Setting up from a file

Instead of clicking, you can set Spool Center up from a file – handy when another system (Ansible, a server product) sets up the print server. You do not need it: without the setting `CONFIG_FILE` nothing changes.

1. Put the template [`spoolcenter.example.toml`](https://github.com/soleil0815/spoolcenter/blob/main/spoolcenter.example.toml) next to `docker-compose.yml` as `config/spoolcenter.toml` and adapt it. JSON works the same way (`.json`).
2. Add the line `- ./config:/config:ro` under `volumes` in `docker-compose.yml`, and `CONFIG_FILE=/config/spoolcenter.toml` in `.env`.
3. `docker compose up -d`. **Settings** then shows the card **Configuration file** at the top, with the time it was last applied and all errors.

**What the file can set:** settings, local admin, HTTPS certificate, Active Directory, OpenID Connect, API tokens and printers. A section that is missing stays as it is and can still be changed in the web interface. What is in the file is locked there. Pausing, resuming and test pages always work.

**Printers:** new ones are created, existing ones with the same queue name are adapted. Printers that are not in the file stay – except with `remove_unlisted_printers = true`, then they are deleted. If a printer is switched off when it is created, Spool Center tries again every minute.

**Only the address:** with `address = "192.0.2.10"` instead of `uri` and `driver`, Spool Center finds out the rest itself, like a click on **Query**: driverless if the printer can do it; otherwise the driver for exactly this model; otherwise a description the printer itself provides by IPP. Printers without IPP (port 9100) are asked for their model by SNMP. If there is no sure answer, Spool Center does not guess but shows the error on the card **Configuration file**; then enter `uri`, `driver` and, if needed, `ppd`. Only a new printer or a new address is asked – what works stays as it is.

**Passwords** are never in the file but in files of their own that it points to (`password_file`, `client_secret_file` …), e.g. Docker or Podman secrets. They may belong to root.

**Changes** to the file or to a secret are taken over within seconds, without a restart. If the file has mistakes, nothing changes at all: printing goes on with the last valid state, and the mistake is in the container log and in the settings. Check it beforehand: `docker exec spoolcenter spoolcenter-config-check /config/spoolcenter.toml`.

**Section removed:** what it set stays and can be changed again. Only API tokens from the file stop working. **Redundancy:** put the same file on both servers; settings, Active Directory and printers are only taken over by the active one.

## Sign-in with OpenID Connect

If you have a single sign-on service (Authelia, Keycloak, Entra ID …), admins can use it to sign in to Spool Center. The local admin stays as an emergency login.

1. Open **Settings → Sign-in and API** and copy the **redirect address**.
2. Create a client at the sign-in service: confidential with a secret (or public with PKCE), flow "authorization code", exactly this redirect address, scopes `openid profile email groups`.
3. Enter address, client ID, secret and **admin group** in Spool Center, then **Check and save**. The sign-in page now has a second button.

- **Only the admin group gets in.** The sign-in cannot be switched on without one; otherwise everybody known to the service could get in.
- **Redirect address:** it follows the address in the browser. If you open Spool Center under several names, register it for each of them.
- **Entra ID** sends groups as object IDs: enter that as the admin group and switch on the groups claim in the app's token. Under **More options**, remove the scope `groups`, which Entra ID does not know.
- **Own certificate authority:** store its certificate (PEM) on the card. The connection to the service is always checked.
- **Signing out** only ends the session in Spool Center. A session ends after 24 hours at the latest.
- **Redundancy:** the setting belongs to each server, so enter it on both (each server has its own redirect address, plus the shared one).

This is tested against a simulated service in the automatic tests, not with each of the products named.

## Access for programs (API tokens)

Programs sign in with a token instead of a user name and password: **Settings → Sign-in and API → New token**. It is shown only once. **Read** may look at everything, **Manage** may also change it – except tokens and the sign-in with OpenID Connect. Give programs that only monitor the right Read.

```sh
curl --cacert ca.pem -H "Authorization: Bearer sc_…" https://print.company.local:8631/api/printers
```

| Call | Purpose |
|---|---|
| `GET /api/printers` | printers with state and supply levels |
| `POST /api/printers` | create a printer |
| `PUT /api/printers/NAME`, `DELETE /api/printers/NAME` | change or delete a printer |
| `GET /api/jobs`, `GET /api/jobs?which=completed` | waiting and completed jobs |
| `GET /api/settings`, `PUT /api/settings` | settings |
| `GET /api/diagnose` | diagnostics |

Requests and answers are JSON. The log shows the token with its name (`token:NAME`). The calls may change until version 1.0; changes are listed in the changelog. Tokens belong to one server.

## Backup

Under **Settings → Backup and diagnostics**, **Download backup** saves printers (with their AD groups), defaults, settings, Active Directory, data protection sheet, e-mail settings and templates as a JSON file – without passwords.

**Restore backup …** creates missing printers and templates; existing ones stay unchanged. Driverless printers must be reachable, because Spool Center queries them when creating them. Active Directory is restored if none is set up here yet; you enter the password of the service account again. The result shows what happened.

**Download as configuration file** gives you the same setup as `spoolcenter.toml`. With it, an empty server sets itself up when it starts (see *Setting up from a file*). Passwords, keys and certificates are not included; what is missing is written at the top of the file. Templates of Deployment and the data protection sheet are only in the JSON backup.

**Save automatically:** switched on, Spool Center writes both – `spoolcenter.json` and `spoolcenter.toml` – to the folder `data/backup` on the server shortly after every change, and also keeps the last 20 versions with the date in their names. Whether it works is shown right below the switch.

For the backup to survive a failure of the server, it belongs on another device. Enter a mounted disk or network share under `volumes` in `docker-compose.yml`, e.g. `- /mnt/nas/spoolcenter:/data/backup`, and run `docker compose up -d`. The folder must be writable for the user in the container.

**A new server from the backup:** put `spoolcenter.toml` into the folder `config` next to `docker-compose.yml`, enter `CONFIG_FILE`, add the missing passwords and start. Or start empty and restore `spoolcenter.json` in the web interface.

For a complete backup (with admin account and log), back up the folder `./data` – preferably with the container stopped.

## Printer data and e-mail

Under **Settings → Monitoring** you decide how Spool Center asks the printers by SNMP and whether it sends e-mails.

### What the overview shows

- **Counter:** how many pages the printer has printed in total, and how many of them in the last 30 days. The history starts on the first day Spool Center read the counter; until then the shorter time is shown.
- **Serial number**, which the search field finds as well.
- **Enough for about … pages:** only if the printer counts its supplies in pages. It is the printer's own estimate. Many models report percentages only, then the line is missing.

State and supply levels still come by IPP. Page counter, serial number and remaining pages usually come by SNMP. Printers without IPP (port 9100) now show supply levels too if they answer to SNMP. A printer connected to a router by USB usually tells nothing.

### Setting up SNMP

In most networks there is nothing to do: the usual community `public` is entered.

1. **Another community:** enter it under **Communities**, one per line, at most five. Spool Center tries them on every device.
2. **SNMP v3:** **Add user**, at most five. Name, methods and passwords must be the same in the printer. Choose SHA-256 and AES-128 if the printer can do it; MD5 and DES are only there for old devices. Passwords need at least eight characters.
3. **Save**, then enter the address of a printer under **Try it** and click **Test**.

**A printer with its own access:** under **More actions → Edit …**, at the very bottom in **SNMP**. There you can also switch SNMP off for a single printer.

**Switching SNMP off completely:** empty the list of communities and remove all users.

A community travels through the network unencrypted and is hardly a protection. What matters is to switch off **writing** by SNMP in the printer (often the community `private`). Spool Center only reads.

### Setting up e-mails

Everything is off until you switch it on.

1. **Report about all printers:** daily, weekly or on the first of the month, at the time you choose (time zone `TZ` in `.env`).
2. **Tell me at once when supplies run low:** one e-mail as soon as a level reaches the limit. The next one comes only after the supply was replaced and runs low again.
3. **Tell me at once about faults:** paper jam, paper empty, cover open and the like. Only what is there in two queries in a row is reported, so after about five to ten minutes. A printer that is switched off is no fault.
4. **Recipients:** a person or your ticket system. Immediate messages come one per printer, so each becomes a ticket of its own.
5. Enter the **mail server**, then **Save and send report now**.

| Encryption | Usual port |
|---|---|
| STARTTLS | 587 |
| TLS | 465 |
| None | 25, only for internal servers without sign-in |

Spool Center sends a password only over an encrypted connection. If an e-mail does not get through, this page shows the reason, and Spool Center tries again after 15 minutes.

The e-mails contain printer name, location, model, state, supply levels, counter and serial number. They say nothing about print jobs or users.

**Backup and redundancy:** the e-mail settings are in the backup (JSON), the password is not. SNMP access is left out completely, because it consists of passwords. Neither is in the configuration file. With redundancy, everything goes to the second server encrypted, and only the active server sends e-mails.

## Data protection sheet

Under **Settings → Data protection** there is a sheet for your management or the data protection officer: an entry for the record of processing activities under Art. 30 GDPR. What Spool Center knows itself is already filled in.

1. **Please fill in:** these fields still need something only you know, e.g. name and address of the organisation.
2. **Automatic:** these texts come from the present settings, e.g. time limits for deletion, encryption and who may sign in. When the settings change, the text changes too. If something does not fit, simply write over it.
3. **Save and print** opens the browser's print dialog. There you can also choose **Save as PDF**. Empty fields get lines to fill in by hand, and there is room for signatures at the bottom.

**Checking it later:** if something has changed since you last saved, the field says **changed since last saved**. If you have a text of your own there, you see below it what applies according to the present settings. **Use the automatic text** discards yours. With **Save** you confirm the present state.

**Points somebody might ask about** lists what may be noticed in a review, e.g. connections without encryption. This box is not printed.

The **legal basis** is only a suggestion. The sheet helps with filling in and does not replace legal advice. What printers store themselves and how long Docker or Podman keeps the container log is something Spool Center cannot know – that belongs under **Further measures on site**.

What you enter is part of the backup (JSON) and, with redundancy, is copied to the second server. It is not in the configuration file or the diagnostic package.

## Diagnostics

Under **Settings → Backup and diagnostics** Spool Center checks itself and shows what is not right – as **Error**, **Warning** or **Note**: the container's health check, CUPS and the other services, printers (device ID for Windows, paused, error messages of the printer, generic PostScript driver), waiting and failed jobs, HTTPS certificate, redundancy, free space, errors in the log and templates with deleted printers.

**Download diagnostic package** creates a ZIP file to pass on when you need help:

- `summary.txt` – findings and the most important facts, `diagnose.json` – all details (versions, services, health check, printers, jobs, certificate, redundancy, database, settings, `.env`), `log.txt` – the newest lines of the program log and of the container start.
- **Anonymized:** IP addresses, host and domain names, e-mail addresses, AD paths and user names are replaced by placeholders such as `ip-2 (private)` or `host-1` – the same value always gets the same placeholder in the package, so connections stay visible. **Kept on purpose** are queue and display names of the printers, models, drivers and printer UUIDs. **Never included** are passwords, keys, pairing and setup code, document names, user names of print jobs, printer locations and their AD groups (only their number). Nothing is sent anywhere by itself.

**Without the web interface** (e.g. when Docker reports the container as "unhealthy"):

```sh
docker exec spoolcenter spoolcenter-diagnose                                  # findings as text
docker exec spoolcenter spoolcenter-diagnose --zip > spoolcenter-diagnose.zip # the package
```

`--lang de` or `--lang en` chooses the language. The program log is also kept in `data/app/log/spoolcenter.log` (at most about 3 MB, older parts are dropped).

## Redundancy (two servers)

Two Spool Center servers can share one **shared address** that clients print to. It always belongs to the **active** server; the other one is **passive** and stands by. If the active server fails, the other one takes the address over within a few seconds, and printing simply goes on. Everything is set up in the web interface: one server becomes the **master**, the second one is paired with it as **standby** using a **pairing code**.

![Two servers, one shared address](img/redundancy-en.svg)

- **Shared address:** keepalived (VRRP) in the container puts it on the active server's network card. The two servers talk directly to each other, not to the whole network.
- **Configuration:** You change printers, templates and settings on the active server. The passive server fetches them every 30 seconds and mirrors them; its web interface is read-only.
- **Bonjour/AirPrint:** Only the active server announces the printers, under the same name on both servers. Macs and iPhones find the printers again after a switch.
- **Windows and Mac:** The scripts under **Deployment** point to the shared address automatically (or to the name under *Server address for clients*, see *One certificate for both servers*).
- **No taking back:** When the failed server returns, it stays passive. There is no second switch – and so no second short interruption.

**Is it worth it?** For three printers in an office, one server is usually enough: if it fails, you restart it. Redundancy pays off when many people depend on printing, when the server runs on hardware that can fail, or when updates and maintenance must not interrupt printing.

### Requirements

- **Two servers** (or VMs) with Spool Center in the **same network segment** (same subnet, no router in between).
- **A third, free IPv4 address** in that subnet as the shared address. It must not belong to any device and must be **outside the DHCP range**. Reserve it in the router or IP address management. Spool Center checks whether the address is already in use and then does not take it.
- **The right `NET_ADMIN`** for the container. The project's `docker-compose.yml` contains it (`cap_add: [NET_ADMIN]`). Only the start script and keepalived keep it; CUPS, Bonjour and the web interface run without. If it is missing, the redundancy card shows a note.
- **Firewalls between the servers** allow VRRP (IP protocol 112) and TCP to the web port (default 8631), in both directions.
- **Time:** The clocks of the two servers may differ by at most two minutes (NTP).
- **The same Spool Center version** on both servers.
- `BONJOUR=true` or `BONJOUR=false`. With `BONJOUR=host` the server's avahi would announce the printers on both servers; that does not work with redundancy.

### Setting up

In the example: server 1 has `192.168.0.247`, server 2 has `192.168.0.249`, the shared address is `192.168.0.250`.

1. Set **server 1** up as usual: admin account, printers, templates.
2. On server 1, **Settings → Redundancy → Make this server the master**: enter `192.168.0.250/24` as **Shared address** (`/24` is the network's prefix, 255.255.255.0), keep or change the **Bonjour name** and click **Make master**.

   ![Make this server the master, or pair it with a master](img/cluster-setup-en.jpg)

3. Spool Center shows the **pairing code** (starts with `SPC1-`). Copy it with **Copy**. The code is only visible now and works for exactly one pairing – if it gets lost, simply create a new one. Server 1 now holds the shared address alone and waits for the standby.

   ![The pairing code – shown only once](img/cluster-code-en.jpg)

4. Install **server 2** and create its admin account with its own setup code. You need no printers there – it takes everything over from the master.
5. On server 2, **Settings → Redundancy → Pair with a master**: enter server 1's own address as **Address of the master** (`192.168.0.247`, not the shared address), paste the code and click **Pair**. Confirm the question: server 2's printers, templates and settings are replaced by the master's.
6. After a few seconds both servers show their state at the top left: server 1 **Active**, server 2 **Passive**. While pairing, keepalived takes the address over; it is unreachable once for about five seconds.
7. **Clients:** Create the Windows and Mac scripts under **Deployment** again – they now contain the shared address – and replace them in Group Policy, Intune or your MDM solution. Macs and iPhones that added a printer via Bonjour before add it again once (it is now called "Printer @ spoolcenter").
8. **Web interface:** from now on open it via the shared address (`https://192.168.0.250:8631`); it always leads to the active server.

![Settings → Redundancy: master with paired standby](img/cluster-en.jpg)

**Keeping the old address:** Clients that already print to your existing server need no change if its address becomes the shared address. Give server 1 a new fixed address in its operating system (e.g. `.247`) and enter the **old address** as shared address in the step "Make master". Then pair server 2 – Windows printers, Macs and scripts keep printing.

### Managing the pairing

Under **Settings → Redundancy** each server shows its state, the partner, whether it is reachable and when the configuration was last taken over. Below, depending on the role, are these buttons:

| Button | Where | What happens |
|---|---|---|
| New pairing code | master | The previous code stops working. A paired standby is disconnected; then you pair a server with the new code – e.g. when the standby is replaced. |
| End redundancy | master | Both servers work on their own again, the shared address is given up. Clients printing to it no longer reach a server until you change them or set the redundancy up again. |
| Remove pairing | standby | The standby works on its own again and keeps its configuration. The master keeps the shared address and waits for a new standby. |
| Make master | standby | Only if the old master is gone for good: the standby becomes the master, keeps the shared address and gets a new pairing code for a new standby. If the old master is reachable, its redundancy is ended. |

If the partner cannot be reached when you remove the pairing, Spool Center tells you. When it comes back later, it notices that it is no longer paired and does not take the shared address; if the partner keeps saying so for 10 minutes, it ends its pairing by itself (a shorter answer like that – which anybody could fake – changes nothing).

### What happens when …

| Situation | What happens |
|---|---|
| The active server fails (power, network, crash) | After about 3 seconds the partner takes the shared address and switches Bonjour on. Windows keeps printing at once; after a hard failure, Macs and iPhones may need up to two minutes (their Bonjour cache). |
| The container is stopped normally (`docker compose down`, update) | The server gives the address up at once (about one second). |
| CUPS or the web interface of the active server stops working | The health check notices within about 10 seconds; the server gives the address up and the partner takes over. |
| The failed server returns | It stays passive, takes over the changes made in the meantime and is the reserve again. |
| You want the address back on the master | Restart the container on the active server (`docker compose restart`) – the partner takes over. |
| Both servers start at the same time | The master becomes active. |
| The shared address is already in use | The server does not take it, shows **Address conflict** and checks again every ten seconds. |

**Jobs waiting in the queue** of a failing server are on its disk and have to be printed again. Completed jobs and the log stay on the server that printed them.

### What is copied – and what is not

| Copied to the passive server | Separate on each server |
|---|---|
| Printers: address, driver, name, location, AD groups, sharing, defaults (tray, paper, duplex, colour), paused / not accepting jobs | Admin account and password – best use the same password on both servers |
| Settings (address for clients, hide document names, OUs with printer groups) and Active Directory from the web interface (service account password encrypted) | All values of `.env`, also an Active Directory set there |
| Templates for the deployment scripts (Windows and Mac), entries of the data protection sheet, SNMP and e-mail | Sign-ins: after a switch you sign in again |
| | Print jobs, log, supply levels and page counters (each server queries the printers itself) |

If the passive server's configuration ever differs from the active one's (e.g. after a crash), it notices by itself and repairs it.

**On the passive server** a note at the top links to the active server. Buttons that would change the configuration are disabled, and the server refuses such changes. Creating scripts, viewing jobs and log and printing test pages work as usual.

### Security of the redundancy

- **Pairing code:** It contains a random key (256 bits). Whoever knows it can pair a server – treat it like a password until the pairing is done. It is shown only once and works for exactly one pairing: when pairing, both servers derive a new key from it with one random value each and use only that one. Whoever sees the code later can neither pair a server nor speak for the partner (unless they also recorded the pairing traffic itself – so pair over HTTPS, and only in a network you trust). When the standby leaves the pairing, the master waits with a new key – create a new code for the next standby. A new code makes the old one invalid.
- **Synchronisation:** Every request between the servers and every answer is signed with HMAC-SHA256 and this key, content included. A server only accepts requests that are at most two minutes old, and each only once. The pairing request is accepted from any address in the same network, but only with the key; after that a server only answers its partner's address. Neither side uses data that is not signed correctly.
- **Network:** The configuration travels over HTTPS without certificate check, or plain HTTP with `WEB_HTTPS=false` (it contains no passwords); the signature with the pairing key protects it against changes. VRRP runs only between the two servers; keepalived ignores VRRP packets from other addresses. Like every VRRP solution this assumes a trusted local network.
- **`NET_ADMIN`** allows changing addresses of the server's network card. Spool Center gives this right only to the start script and keepalived; if you never use redundancy, you can remove the two `cap_add` lines from `docker-compose.yml`.
- The redundancy settings are in `data/app/cluster.conf` (readable only by Spool Center). The web interface writes the file – please do not edit it by hand.

### Troubleshooting the redundancy

**Settings → Redundancy** shows the state; details are in the container log:

```sh
docker compose logs spoolcenter | grep -i -E "redundancy|keepalived|vrrp"
```

| Display / message | Cause and solution |
|---|---|
| **Address conflict** | Another device uses the shared address. Free the address – or end the redundancy and set it up again with a free address. |
| **Missing right** | The container lacks `NET_ADMIN`: add the `cap_add` lines to `docker-compose.yml`, then `docker compose up -d`. |
| **Fault** | CUPS or the web interface on this server is not healthy, or `BONJOUR=host` is set. See the log. |
| "The master does not accept this code" | The code is old or was copied incompletely. Create a new code on the master. |
| "… is not a Spool Center master" | No redundancy is set up on the other server (yet), or the address is wrong. |
| "… must be in the same network" | Servers and shared address are in different subnets – VRRP cannot work like that. |
| Partner **not reachable** | Firewall blocks the web port, partner off, address changed. |
| "… clocks … more than two minutes" | Set up NTP on both servers. |
| Both servers show **Active** | They do not hear each other's VRRP packets: allow IP protocol 112 between them. |
| "The partner runs version …" | Bring both servers to the same version (update one after the other). |

## Security

- CUPS is managed only through its local socket. The old CUPS web interface is switched off, and CUPS refuses administration requests from the network.
- Admin passwords are hashed with scrypt. Sessions are kept on the server, cookies are `HttpOnly` and `SameSite=Strict`; every change needs a CSRF token and passes an origin check. After repeated failed sign-ins Spool Center slows down further attempts.
- Strict Content Security Policy, no external scripts or fonts.
- The web interface runs as its own user without root rights.
- **HTTPS:** The web interface speaks HTTPS (see *HTTPS certificate*); sign-in and session never travel unencrypted.
- Please report security problems as described in `SECURITY.md` in the project.

## Troubleshooting

| Problem | Solution |
|---|---|
| The container does not start, port 631 in use | Remove the server's CUPS completely (see Installation). |
| iPhone or iPad asks whether this is still the previously used printer | The server's certificate has changed. That is normal after storing or renewing an own certificate, and once after the update from 0.17.0 or older: tap **Continue**. With redundancy, store one certificate on both servers. If the question comes without such a reason, first check that it really is your server that answers. |
| Macs and iPhones find no printers | Printer shared? Same subnet? UDP 5353 open? If the server runs its own avahi-daemon, set `BONJOUR=host`. |
| "The printer does not provide everything needed for driverless printing" | Switch AirPrint on in the printer's web interface (some printers only report the details with it) – or choose "PostScript" or a driver by model. |
| "The printer answers neither via IPP nor raw printing" | Check the address; is the printer on? Firewall between server and printer (TCP 631, 9100)? |
| Windows says "The printer already exists" when setting it up, although it does not | Windows needs manufacturer and model in the printer's device ID; the generic PostScript driver lacks them. Spool Center adds them itself – for existing printers once at the first start after the update. Then simply run the script again. |
| After a change the agent reports "The specified printer already exists", and the printer is called "name @ server" | Windows 11 created the printer, but under a name of its own. From version 4 on, the agent gives it the right name at its next run: download the current package under **Deployment** and replace `spoolcenter-agent.ps1` on the share. |
| The agent reports "NOT POSSIBLE YET" | The computer cannot use the server at the new address; the reason is in brackets. With `https://` it is usually the certificate: does the computer trust the certificate authority, and is the name from the policy in the certificate? The previous printer is kept until then. |
| Docker or Dockhand report the container as "unhealthy" although everything works | Containers that Watchtower or Dockhand recreate with their old settings keep the health check from before HTTPS. Spool Center answers it again; cleaner is to recreate the container once (`docker compose up -d --force-recreate`), then the current check applies. |
| The Windows script sets nothing up | Run it as a computer startup script or in the system context. Check the log under `%ProgramData%\SpoolCenter\`. |
| The agent reports an error with `0x80070010`, but the printer is nowhere to be seen | Windows has kept an invisible pairing of a printer that was removed earlier. The agent from version 6 on clears it by itself: download the current package under **Deployment**, replace `spoolcenter-agent.ps1` in the share and update the Group Policy (`gpupdate /force`) or restart the computer. |
| Two-sided printing or colour is missing on one Windows computer, others have it | Windows used remains of an earlier setup and did not ask the printer what it can do. Delete the printer in Settings and start the agent (version 6 or newer): it checks this after setting up and, if needed, sets the printer up once from scratch. If the log then shows a note, restart the computer and repeat. |
| The Group Policy agent sets nothing up | Does it run under Computer Configuration as SYSTEM? For the immediate task, the user account must be `NT AUTHORITY\SYSTEM`, not `%LogonUser%`. Laptop on battery: switch off the condition "only on AC power". Check the server address in the policy. Then `gpupdate /force` and start the agent with `-Check`. Log: `%SystemRoot%\Logs\SpoolCenter\agent.log`. |
| A removed printer comes back after a restart as "name @ server" | Windows 11 creates a device next to the queue for every IPP printer (Device Manager → Software devices). From agent version 3 and Spool Center 0.15 on, the agent and the Windows script remove both. Delete printers removed by an older version once by hand in Settings. |
| A computer gets more printers than intended | **Assignment from Spool Center** is ticked in **Spool Center server**: then all shared printers come, those without an AD group to every computer. Untick it and maintain the list **Printers** – or set AD groups in Spool Center. A printer in the list with an empty right side goes to every computer of the GPO. |
| Setup code lost | It is in the container log (line with "setup code") and in `data/app/setup-code.txt`. |
| Admin password forgotten | Download a backup (if a session is still open), stop the container, remove `data/app/spoolcenter.db`, start the container and create an admin account with the new setup code. The queues in CUPS stay; settings and templates come back with "Restore backup". |

The container log shows details: `docker compose logs -f spoolcenter`. What Spool Center finds itself is shown under **Settings → Backup and diagnostics** – when asking for help, attach the diagnostic package.

## Data

Everything is in the folder `./data` next to `docker-compose.yml`:

| Folder | Contents |
|---|---|
| `data/cups` | CUPS configuration, queues, printer descriptions |
| `data/spool` | waiting jobs and the job history |
| `data/backup` | automatic backup of the configuration, if switched on |
| `data/app` | admin account, sessions, settings, templates, redundancy, program log (`log/`) |

Spool Center writes the CUPS configuration files again at every start; settings for the start belong in `.env`, everything else you set in the web interface.

**Licence:** Spool Center is free software under the GNU Affero General Public License, version 3 or later (AGPL-3.0-or-later). Version, licence and a link to the source code are at the bottom of the sidebar.
