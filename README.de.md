# Spool Center

Änderungen siehe [CHANGELOG.md](CHANGELOG.md) (englisch). · [English version](README.md) ·
**Handbuch:** [online](app/static/help/manual.de.md) · [PDF](app/static/help/SpoolCenter-Handbuch.pdf) – auch unter *Hilfe* in der Weboberfläche

Ein moderner Druckserver auf Basis von CUPS – mit einer Weboberfläche, die
sich angenehm bedienen lässt. IP-Adresse eines Druckers eingeben, Spool Center
liest Modell, Fächer, Duplex und Füllstände selbst aus, gibt die Warteschlange
im Netz frei und erzeugt fertige Skripte, die die Drucker auf Windows-Rechnern
einrichten.

Die Weboberfläche gibt es auf **Deutsch und Englisch**.

> **Hinweis:** Spool Center ist in erster Linie für den eigenen Gebrauch
> entstanden. Die Nutzung erfolgt auf eigene Verantwortung.

<p align="center">
  <img src=".github/readme/printers-de.png" alt="Drucker mit Füllständen, Freigabeschalter und Adresse für Clients" width="100%"><br>
  <sub>Drucker mit Füllständen, Freigabeschalter und der Adresse für Clients</sub>
</p>

<table>
  <tr>
    <td width="50%"><img src=".github/readme/add-de.png" alt="Drucker hinzufügen – Adresse eingeben, den Rest liest Spool Center aus"><br><sub>Drucker hinzufügen – Adresse eingeben, den Rest liest Spool Center aus</sub></td>
    <td width="50%"><img src=".github/readme/deploy-de.png" alt="Verteilung – Drucker ankreuzen, Skript für Gruppenrichtlinie oder Intune erhalten"><br><sub>Verteilung – Drucker ankreuzen, Skript für Gruppenrichtlinie oder Intune erhalten</sub></td>
  </tr>
  <tr>
    <td width="50%"><img src=".github/readme/log-de.png" alt="Protokoll – wer hat wann von welchem Rechner wie viele Seiten gedruckt"><br><sub>Protokoll – wer hat wann von welchem Rechner wie viele Seiten gedruckt</sub></td>
    <td width="50%"><img src=".github/readme/printers-en.png" alt="Dieselbe Oberfläche auf Englisch"><br><sub>Dieselbe Oberfläche auf Englisch</sub></td>
  </tr>
</table>

## Neu: Druckerverteilung per Gruppenrichtlinie

Die Druckerverteilung der Gruppenrichtlinien-Einstellungen gibt es für IPP-Drucker nicht. Spool Center
bringt sie zurück – als **ADMX-Vorlage** und festen **Agenten**, die du **einmal** in die Domäne holst.
Danach weist du Drucker nur noch in der Gruppenrichtlinie zu; kein Skript muss neu erzeugt werden, wenn
Drucker dazukommen oder wegfallen.

1. **Vorlage und Agent (ZIP)** unter *Verteilung* in Spool Center oder von der
   [Release-Seite](https://github.com/soleil0815/spoolcenter/releases/latest) laden
   (`spoolcenter-gpo-de.zip` / `spoolcenter-gpo-en.zip`; die Vorlage ist zweisprachig).
2. `PolicyDefinitions` in den zentralen Speicher kopieren, den Agenten z. B. ins NETLOGON legen.
3. In einer GPO den Agenten als SYSTEM starten lassen – als Startskript oder, für Laptops mit VPN,
   als sofortige Aufgabe.
4. Unter *Administrative Vorlagen → Spool Center* den Server eintragen und die Liste
   **Warteschlange → AD-Gruppen** pflegen.

- **Zielgerichtet:** Jeder Rechner bekommt nur die Drucker seiner AD-Gruppen, verschachtelte Gruppen
  eingeschlossen – wie die Zielgruppenadressierung, nur für IPP.
- **Mandantenfähig:** Die Listen mehrerer GPOs werden zusammengeführt – eine GPO je Abteilung,
  Standort oder Admin.
- **Räumt selbst auf:** Wer aus einer Gruppe fliegt, verliert den Drucker, ohne Neustart. Ohne
  Domänencontroller oder Server wird nichts entfernt.
- **Auch unterwegs:** Der Agent läuft alle 30 Minuten und holt Drucker nach, sobald das VPN steht.
- **Sanfter Umstieg:** Drucker aus dem bisherigen Windows-Skript übernimmt er. Die einfache Verteilung
  per Skript bleibt für kleine Umgebungen.
- **Abgesichert:** läuft im eingeschränkten Sprachmodus (AppLocker, App Control); Testlauf ohne
  Änderungen mit `-Check`.

### So sieht das aus

<img src=".github/readme/gpo-page-de.png" alt="Verteilung → Windows: Gruppenrichtlinie in Spool Center: Vorlage und Agent herunterladen, darunter die Warteschlangennamen" width="100%">

Eine GPO für die Rechner, darin der Server, die Druckerliste und für die Benutzer der Standarddrucker
(Einstellungsbericht der Gruppenrichtlinienverwaltung, Beispielwerte):

<img src=".github/readme/gpo-policy-de.png" alt="Einstellungsbericht: Spool-Center-Server druck.firma.local, Druckerliste labor-farbe → GG-Drucker-Labor, verwaltung → GG-Drucker-Verwaltung und GG-Drucker-Chef, empfang ohne Gruppe; Standarddrucker empfang" width="100%">

Den Agenten starten – als Startskript für Rechner im Haus und zusätzlich als sofortige Aufgabe für
Laptops mit VPN (läuft bei jeder Aktualisierung der Gruppenrichtlinie, also auch, sobald das VPN steht):

<img src=".github/readme/gpo-task-de.png" alt="Sofortige Aufgabe als NT-AUTORITÄT\SYSTEM mit höchsten Privilegien, powershell.exe mit dem Agenten aus dem NETLOGON, nicht nur im Netzbetrieb, nicht nur einmal anwenden; dazu das Startskript" width="100%">

### Beispiele

| Du willst … | So geht's |
|---|---|
| **alle Drucker an alle Rechner** (kleines Büro) | GPO an der Rechner-OU, unter **Drucker** alle Warteschlangen eintragen, rechte Seite leer lassen. |
| **Drucker je Etage oder Abteilung** | Je Drucker eine AD-Gruppe, z. B. `GG-Drucker-Labor`. In **Drucker**: `labor-farbe` → `GG-Drucker-Labor`. Rechnerkonten in die Gruppe – verschachtelte Gruppen zählen mit. Wechselt ein Rechner die Gruppe, wandert der Drucker beim nächsten Lauf mit. |
| **einen Drucker für mehrere Gruppen** | Gruppen mit Komma trennen: `verwaltung` → `GG-Drucker-Verwaltung, GG-Drucker-Chef`. |
| **mehrere Abteilungen oder Mandanten mit eigenen Admins** | Den **Spool-Center-Server** einmal in einer GPO an der Domäne. Jede Abteilung bekommt eine eigene GPO an ihrer OU, nur mit der Liste **Drucker**. Die Listen werden auf dem Rechner zusammengeführt. |
| **Laptops, die per VPN arbeiten** | Den Agenten zusätzlich als **sofortige Aufgabe** starten (Bild oben). Er richtet die Drucker ein, sobald das VPN steht, und läuft danach alle 30 Minuten von selbst. |
| **einen Standarddrucker je Benutzergruppe** | In einer GPO für die Benutzer **Standarddrucker** mit dem Warteschlangennamen; per Sicherheitsfilterung auf die Gruppe beschränken. |
| **die Zuordnung lieber in Spool Center pflegen** | In **Spool-Center-Server** „Zuordnung aus Spool Center statt der Liste“ anhaken, Liste leer lassen, die AD-Gruppen beim Drucker in Spool Center eintragen. Nie beides. |

### Typische Stolperfallen

- **Anmeldeskript statt Startskript:** Der Agent muss unter *Computerkonfiguration* als **SYSTEM** laufen,
  sonst darf er keine Drucker für den ganzen Rechner einrichten.
- **Sofortige Aufgabe mit `%LogonUser%`:** Benutzerkonto auf `NT-AUTORITÄT\SYSTEM` stellen.
- **„Nur im Netzbetrieb“** in den Bedingungen: ausschalten, sonst läuft sie auf Laptops im Akkubetrieb nicht.
- **Liste und „Zuordnung aus Spool Center“ zugleich:** Mit Haken wird die Liste nicht verwendet.
- **IP-Adresse statt Name** bei verschlüsseltem Druck: Der Name muss zum Zertifikat passen – am besten
  den vollständigen Namen eintragen.
- **Testen ohne Risiko:** `spoolcenter-agent.ps1 -Check` in einer PowerShell als Administrator zeigt
  Richtlinie, Gruppen des Rechners und was der Agent tun würde, ohne etwas zu ändern.

Alles Weitere im Handbuch: [Verteilung per Gruppenrichtlinie](app/static/help/manual.de.md#verteilung-per-gruppenrichtlinie).

## Funktionen

- **Drucker abfragen:** IP oder Hostname eingeben, Spool Center liest Modell,
  Papierfächer, Formate, Duplex, Farbe und Status per IPP aus.
- **Im Netzwerk suchen:** findet Drucker im eigenen Netz und in anderen Subnetzen
  (z. B. einem eigenen Druckernetz), mit Modell und Standort; schon eingerichtete
  werden übersprungen. Geprüft werden nur die Druckports 631 und 9100.
- **Ohne Treiber:** Warteschlangen per IPP Everywhere, keine Herstellertreiber nötig.
- **Treiber nach Modell:** Für ältere Drucker (z. B. am Port 9100 eines Routers)
  lassen sich die installierten Treiber nach Modell durchsuchen – inklusive des
  HP-Treibers hpcups für praktisch alle HP-Drucker. Der Treiber lässt sich
  später wechseln, ohne die Warteschlange neu anzulegen.
- **Eine Warteschlange pro Fach:** Voreinstellungen (Fach, Format, Duplex,
  Farbe) pro Warteschlange, z. B. „Kyocera Fach 2 – Farbe – Duplex“.
- **Freigabeschalter:** Freigegebene Drucker werden per Bonjour/AirPrint
  angekündigt. Macs, iPhones und iPads finden sie ohne Treiber.
- **Verteilung für den Mac:** dasselbe als Shell-Skript – mit `sudo` starten oder per MDM
  verteilen; die Drucker kommen treiberlos mit Duplex und Fächern.
- **Verteilung für Windows:** Drucker ankreuzen, Skript erzeugen, fertig. Für
  Gruppenrichtlinien (Computer-Startskript) und Intune. Es darf bei jedem Start
  laufen, bemerkt geänderte Adressen und kann alte Drucker entfernen. Ein
  zweites kleines Skript setzt auf Wunsch den Standarddrucker. Zusammenstellungen
  lassen sich als Vorlagen speichern („Verwaltung“, „Labor“ …).
- **Verteilung per Gruppenrichtlinie:** ADMX-Vorlage und ein fester Agent, einmal
  importiert – danach Drucker und AD-Gruppen nur noch in der Gruppenrichtlinie
  zuweisen, wie früher mit den Gruppenrichtlinien-Einstellungen, ohne neue Skripte.
- **Active Directory in der Weboberfläche:** Anmeldung der Admins, AD-Gruppen aus dem
  Verzeichnis auswählen; LDAPS, StartTLS oder Kerberos (ohne Zertifikat auf den
  Domänencontrollern, signiert und versiegelt). Das Zertifikat der Domänencontroller holt
  sich Spool Center auf Knopfdruck – mit Fingerabdruck zum Vergleichen.
- **Drucker nach AD-Gruppen:** Ein Skript für alle Rechner – jeder Windows-Rechner
  und Mac in der Domäne bekommt nur die Drucker seiner AD-Gruppen (auch
  verschachtelt), wie die Zielgruppenadressierung, die es für IPP-Drucker nicht gibt.
- **Füllstände:** Toner, Trommel usw. als Balken, wenn der Drucker sie per IPP meldet.
- **Aufträge:** anhalten, fortsetzen, abbrechen, auf einen anderen Drucker umleiten.
- **Protokoll:** wer hat wann von welchem Rechner wie viele Seiten gedruckt
  (Rechnername per DNS oder Bonjour), als CSV exportierbar. Dokumentnamen sind
  standardmäßig ausgeblendet (Datenschutz).
- **Überwachung:** Seitenzähler, Seriennummer und Restseiten per SNMP (v1, v2c, v3); Berichte und
  Sofortmeldungen per E-Mail, z. B. an ein Ticketsystem.
- **Datenschutzblatt:** ein Eintrag für das Verzeichnis von Verarbeitungstätigkeiten
  (Art. 30 DSGVO), ausgefüllt aus den Einstellungen, zum Ergänzen und Ausdrucken.
- **Sicherung:** Drucker, Voreinstellungen, Einstellungen und Vorlagen als Datei.
- **Diagnose:** Befunde auf einen Blick und ein anonymisiertes Diagnosepaket (ZIP) zum
  Weitergeben, wenn du Hilfe brauchst – auch per Befehl: `docker exec spoolcenter spoolcenter-diagnose`.
- **Anmeldung:** lokaler Admin (immer verfügbar, auch als Notfallzugang),
  optional Active Directory.
- **Redundanz (optional):** Zwei Server teilen sich eine Adresse. Fällt der
  aktive aus, übernimmt der andere innerhalb von Sekunden; die Konfiguration
  wird automatisch übertragen. Eingerichtet in der Weboberfläche mit einem
  Kopplungscode. Siehe [Redundanz](#redundanz-zwei-server).
- **Hilfe:** das vollständige Handbuch in der Weboberfläche, auch als PDF.

## Schnellstart

Auf dem Server werden nur `docker-compose.yml` und `.env` gebraucht:

```sh
mkdir spoolcenter && cd spoolcenter
curl -fsSLO https://raw.githubusercontent.com/soleil0815/spoolcenter/main/docker-compose.yml
curl -fsSL -o .env https://raw.githubusercontent.com/soleil0815/spoolcenter/main/.env.example
docker compose up -d
docker compose logs spoolcenter | grep "setup code"
```

Danach `https://SERVER-IP:8631` öffnen (der Browser warnt einmal vor dem selbst signierten Zertifikat), den Einrichtungscode eingeben und das
Admin-Konto anlegen. Der Code steht auch in `data/app/setup-code.txt` und wird
ungültig, sobald der Admin angelegt ist.

Updates: `docker compose pull && docker compose up -d` (oder per Dockhand/Watchtower).
Die Images gibt es für `linux/amd64` und `linux/arm64`.

### Mit Podman, ohne Root

Spool Center läuft auch mit Podman **ohne Root** als systemd-Dienst (Quadlet). Die CI prüft das bei jeder Änderung.

```sh
# einmal als root: Druckport 631 für normale Benutzer öffnen, Dienst ohne Anmeldung laufen lassen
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

Updates: `podman auto-update`. Nicht möglich ist so die Redundanz mit zwei Servern – die gemeinsame Adresse
braucht Root an der Netzwerkkarte des Servers.

### Versionen und Sicherheitsupdates

| Tag | Bedeutung |
|---|---|
| `latest` | neueste Version mit ihrem neuesten Sicherheitsupdate – empfohlen |
| `0.2` | neuester Stand einer Minor-Version |
| `0.2.1` | genau dieses Release |
| `0.2.1-s1`, `-s2` … | Sicherheitsupdates eines Releases: gleiches Programm, neuere Pakete |

Wer Spool Center in ein eigenes Produkt einbaut, nimmt besser ein festes Tag (`0.2.1-s1`) oder den Digest und aktualisiert
bewusst. Für diesen Zweck gibt es außerdem die
[Einrichtung aus einer Datei](spoolcenter.example.toml), API-Token, die Anmeldung mit OpenID Connect und den Schalter
**Nur verschlüsselt drucken** – siehe Handbuch.

Spool Center schaut einmal am Tag bei GitHub nach und zeigt an, wenn es eine neuere Version gibt; installiert wird nichts von
selbst, und über den Server wird nichts übertragen.

Neue Versionen werden von Hand veröffentlicht (Release-Workflow). Einmal im Monat, am **Patchday** (zweiter
Dienstag), wird das Image des neuesten Releases mit den aktuellen Debian- und Python-Paketen neu gebaut,
getestet und als `<version>-s<n>` veröffentlicht – nur wenn sich tatsächlich etwas geändert hat. Das
veröffentlichte Image wird täglich auf bekannte Schwachstellen geprüft. Sicherheitsupdates stehen auf der
[Release-Seite](https://github.com/soleil0815/spoolcenter/releases).

### Voraussetzungen

- Linux-Server oder NAS mit Docker oder Podman (Host-Netzwerk ist nötig), beliebiger
  64-Bit-Prozessor (x86-64 oder ARM64).
- Rund 50 MB Arbeitsspeicher im Betrieb – 256 MB einplanen, besser 512 MB, weil
  das Umwandeln großer Druckaufträge kurzzeitig mehr braucht. Festplatte: rund
  360 MB für das Image, wenige bis einige 10 MB für `./data` und mindestens 1 GB frei für
  wartende Druckaufträge.
- Die Ports **631** (Drucken) und **8631** (Weboberfläche) müssen frei sein.
  Ist CUPS auf dem Server installiert, muss es vollständig weg – unter
  Debian/Ubuntu reicht es nicht, das Paket `cups` zu entfernen:
  `sudo apt remove cups-daemon cups-browsed` und, falls Port 631 weiter belegt ist,
  `sudo systemctl disable --now cups.socket cups.service`.
- Läuft auf dem Server schon ein `avahi-daemon` (viele Linux-Desktops, Synology
  mit eingeschaltetem Bonjour), `BONJOUR=host` setzen und in `docker-compose.yml`
  die Zeile mit `/run/dbus` einkommentieren. Sonst konkurrieren zwei
  mDNS-Dienste miteinander.
  **Hinweis:** Mit dieser Einbindung ist der root-Benutzer des Containers
  (CUPS läuft als root und antwortet jedem Druck-Client) auch root am
  System-D-Bus des Hosts – eine Sicherheitslücke in CUPS würde so bis zum Host
  reichen. Besser den avahi des Hosts abschalten
  (`sudo systemctl disable --now avahi-daemon.socket avahi-daemon`) und
  `BONJOUR=true` lassen; `host` nur, wo das nicht geht.
- Firewall: TCP 631 und 8631, UDP 5353 für Bonjour.

## Drucker auf den Clients einrichten

| Client | So geht's |
|---|---|
| Windows 10/11 | Skript aus „Verteilung“ (GPO/Intune) oder von Hand: *Drucker hinzufügen → „Freigegebenen Drucker über den Namen auswählen“* mit der angezeigten Adresse `http://server:631/printers/NAME` |
| macOS, iPhone, iPad | finden freigegebene Drucker von selbst (Bonjour/AirPrint, gleiches Subnetz) |
| Linux | per Bonjour oder `ipp://server:631/printers/NAME` |

Bonjour reicht nur bis zur Grenze des Subnetzes. In anderen VLANs oder im
Gäste-WLAN die Drucker über ihre Adresse hinzufügen.

### Welche Windows-Versionen gehen?

Für den Agenten der Gruppenrichtlinie und das Windows-Skript:

| Windows | Stand |
|---|---|
| Windows 11, Windows Server 2025 und 2022 | **Geprüft:** einrichten, drucken, Adresse wechseln, entfernen – die Server bei jeder Änderung automatisch, Windows 11 von Hand |
| Windows 10 ab Version 21H2, auch LTSC 2021 | **Geprüft von Hand** (LTSC 2021, mit aktuellen Windows-Updates): einrichten, beidseitiger Druck wird angeboten |
| Älter, z. B. Windows Server 2019 und Windows 10 LTSC 2019 | **Nicht unterstützt.** Der Agent versucht es trotzdem über einen älteren Weg, siehe Handbuch |

### Die Windows-Skripte im Detail

- **Hauptskript:** richtet die Drucker für den ganzen Rechner als IPP-Drucker mit
  dem eingebauten IPP-Klassentreiber ein (wie `Add-Printer -IppURL`). Es braucht
  Administratorrechte, gehört also als *Computer-Startskript* in die
  Gruppenrichtlinie (läuft als SYSTEM) oder als Intune-Plattformskript in den
  Systemkontext – nicht als Anmeldeskript der Benutzer.
- Das Skript merkt sich „seine“ Drucker in der Registry
  (`HKLM\SOFTWARE\SpoolCenter\Printers\<Name>`, Wert `Entry` = Kennung und Adresse) – den
  Kommentar eines IPP-Druckers ersetzt Windows durch Angaben vom Drucker. Andere
  Drucker mit gleichem Namen fasst es nie an, und einen eigenen Drucker, den
  jemand entfernt hat, richtet es wieder ein. „Nicht mehr enthaltene Drucker
  entfernen“ löscht nur Spool-Center-Drucker dieses Servers.
- Protokoll auf dem Client: `%ProgramData%\SpoolCenter\verteilung.log`
  (`deployment.log` bei auf Englisch erzeugten Skripten).
- **Skript für den Standarddrucker:** Der Standarddrucker ist unter Windows
  eine Einstellung pro Benutzer, dieses Skript gehört daher als Anmeldeskript
  in die Benutzerkonfiguration. Es erscheint als zweiter Reiter, wenn ein
  Standarddrucker ausgewählt ist.
- Skripte werden in der Sprache der Weboberfläche erzeugt und als UTF-8 mit BOM
  gespeichert, damit Windows PowerShell 5.1 Umlaute in Namen richtig liest.
- **Gehärtete PowerShell:** Die Skripte nutzen keine Drucker-Cmdlets, keine COM-Objekte und keine
  .NET-Aufrufe. Drucker lesen, anlegen und entfernen sie über die CIM-Klassen `Win32_Printer` und
  `MSFT_Printer` (die Funktion hinter `Add-Printer -IppURL`) und hinterlassen so keine Warnungen
  (Ereignis 4104) im PowerShell-Protokoll. Bei der Ausführungsrichtlinie `AllSigned` die Skripte mit
  dem eigenen Codesignatur-Zertifikat signieren.

## Einstellungen (.env)

Alle Werte mit Erklärung stehen in `.env.example`. Die wichtigsten:

| Variable | Standard | Bedeutung |
|---|---|---|
| `WEB_PORT` | 8631 | Port der Weboberfläche |
| `CUPS_PORT` | 631 | Druckport für die Clients |
| `BONJOUR` | true | `true`, `host` oder `false` |
| `ALLOW_FROM` | all | wer drucken darf, z. B. `192.168.10.0/24` |
| `JOB_HISTORY` | 30d | Aufbewahrung des Protokolls |
| `PAPER_SIZE` | a4 | Standardpapier für neue Warteschlangen (`a4`, `letter`, leer) |
| `POLL_INTERVAL` | 300 | Abfrage der Füllstände in Sekunden |
| `WEB_HTTPS` | true | HTTPS auf dem Webport; `false` nur hinter einem Reverse Proxy, der TLS macht |
| `TRUST_PROXY` | false | hinter genau einem Reverse Proxy auf `true` setzen (Port 8631 nur von ihm erreichbar) |
| `LDAP_*` | leer | Active Directory, siehe unten |

### Active Directory

```env
LDAP_URL=ldaps://dc1.firma.local
LDAP_DOMAIN=firma.local
LDAP_BASE_DN=DC=firma,DC=local
LDAP_ADMIN_GROUP=CN=Druck-Admins,OU=Gruppen,DC=firma,DC=local
```

Alle Mitglieder der Gruppe dürfen sich anmelden, verschachtelte Gruppen
eingeschlossen. Passwörter gehen nur verschlüsselt zum Domänencontroller
(`ldaps://` oder `LDAP_STARTTLS=true`). Bei einer eigenen Zertifizierungsstelle
die CA-Datei nach `data/` legen und `LDAP_CA_FILE=/data/firma-ca.pem` setzen.

### HTTPS

Die Weboberfläche spricht HTTPS auf Port 8631 – ohne Reverse Proxy.
`http://` auf demselben Port wird auf `https://` umgeleitet. Solange kein
eigenes Zertifikat hinterlegt ist, nimmt Spool Center ein selbst signiertes
(und erneuert es beim Containerstart, wenn es in weniger als 30 Tagen
abläuft). Unter *Einstellungen → HTTPS-Zertifikat* hinterlegst
du dein eigenes: PEM oder DER mit Schlüssel (ein verschlüsselter Schlüssel mit
seinem Passwort) oder eine `.pfx`/`.p12`-Datei. Es gilt sofort, ohne Neustart –
auch für verschlüsseltes Drucken (ipps) auf Port 631, das Windows-Skript und
Mac-Skript nutzen, wenn „Verschlüsselt“ eingeschaltet ist.

**Hinter einem Reverse Proxy**, der TLS selbst macht: `WEB_HTTPS=false` und
`TRUST_PROXY=true` setzen, damit Cookies als `Secure` markiert werden und
Herkunftsprüfung und Anmeldebremse den echten Client sehen. Port 8631 dann in
der Firewall nur für den Proxy öffnen.

## Redundanz (zwei Server)

Zwei Spool-Center-Server können sich eine **gemeinsame Adresse** teilen, auf
die die Clients drucken. keepalived (VRRP) im Container schiebt sie innerhalb
von Sekunden zum anderen Server, wenn der aktive ausfällt. Drucker, Vorlagen
und Einstellungen werden am aktiven Server geändert und automatisch zum
passiven übertragen; nur der aktive Server kündigt die Drucker über Bonjour
an, auf beiden unter demselben Namen. Die Windows-Skripte zeigen auf die
gemeinsame Adresse.

Eingerichtet wird alles in der Weboberfläche, ohne Dateien zu bearbeiten: am
ersten Server *Einstellungen → Redundanz → Zum Master machen* mit einer freien
dritten Adresse – er zeigt einen Kopplungscode. Am zweiten Server die Adresse
des ersten und den Code eintragen und *Koppeln* klicken. Voraussetzungen,
bisherige Adresse behalten, was wann passiert, Sicherheit und Fehlersuche
stehen im Handbuch, Kapitel
**[Redundanz](app/static/help/manual.de.md#redundanz-zwei-server)**.

## Daten

Alles liegt in `./data`:

| Ordner | Inhalt |
|---|---|
| `data/cups` | CUPS-Konfiguration, Warteschlangen, Druckerbeschreibungen |
| `data/spool` | wartende Aufträge und das Auftragsprotokoll |
| `data/app` | Admin-Konto, Sitzungen, Einstellungen, Vorlagen, Redundanz, Programmprotokoll |

Spool Center schreibt die CUPS-Konfigurationsdateien bei jedem Start neu;
Einstellungen für den Start gehören in die `.env`, alles andere stellst du in
der Weboberfläche ein.

## Sicherheit

- CUPS wird ausschließlich über seinen lokalen Socket verwaltet. Die alte
  CUPS-Weboberfläche ist abgeschaltet, und CUPS lehnt Verwaltungsanfragen aus
  dem Netz ab.
- Admin-Passwörter mit scrypt gehasht, serverseitige Sitzungen, Cookies mit
  `HttpOnly` und `SameSite=Strict`, CSRF-Token und Herkunftsprüfung bei jeder
  Änderung, Bremse nach wiederholten Fehlanmeldungen.
- Strenge Content Security Policy, keine externen Skripte oder Schriften.
- Die Weboberfläche läuft als eigener Benutzer ohne Root-Rechte.
- Mit Redundanz: Jede Anfrage und Antwort zwischen den beiden Servern ist
  signiert (HMAC-SHA256 mit dem zufälligen Schlüssel aus dem Kopplungscode) und
  wird nach dem Koppeln nur von der Adresse des Partners angenommen; VRRP läuft
  nur zwischen den beiden Servern. Nur das Startskript und keepalived behalten
  `NET_ADMIN`. Einzelheiten im Handbuch, Abschnitt „Sicherheit der Redundanz“.

## Entwicklung

```sh
pip install -r requirements.txt pytest pyflakes
python -m pytest -q
docker build -t spoolcenter:dev .
```

`tests/smoke.py` läuft gegen einen gestarteten Container, `tests/cluster_e2e.py` gegen zwei Container,
die es über die Weboberfläche koppelt (Kopplung, Abgleich, Ausfall, kein Zurückholen, neuer Code,
Standby zum Master machen); beide gehören zur CI.

**Handbuch:** `app/static/help/manual.de.md` und `manual.en.md` zeigt die Hilfeseite an. Nach einer
Änderung daran (oder an den Bildern) `python3 scripts/build_manual.py` ausführen (braucht Playwright mit
Chromium), damit die PDFs neu entstehen – sonst schlägt ein Test fehl.

**Screenshots auf dieser Seite:** `python3 scripts/readme_screenshots.py --password …` (braucht Playwright
mit Chromium) legt in einer frischen Testinstanz neutrale Beispieldrucker an – simuliert von
`scripts/ipp_sim.py`, kein echter Drucker nötig – und erneuert die Bilder in `.github/readme/`
(Deutsch und Englisch). Welche Beispielnamen und Adressen es braucht, steht oben im Skript. Immer
ausführen, wenn sich die Oberfläche sichtbar ändert.

## Lizenz

Spool Center ist freie Software unter der **GNU Affero General Public License, Version 3 oder später**
(AGPL-3.0-or-later) – vollständiger Text in [LICENSE](LICENSE). Rechtlich verbindlich ist nur der
englische Lizenztext.

Kurz gesagt: Jeder darf Spool Center nutzen, weitergeben und verändern, auch gewerblich. Wer eine
**veränderte Version** weitergibt **oder für andere im Netz betreibt**, muss den Quellcode dieser Version
unter derselben Lizenz zugänglich machen. Spool Center kommt ohne Gewährleistung.

Version, Lizenz und ein Link zum Quellcode stehen unten in der Seitenleiste und auf der Anmeldeseite.
Wer eine **veränderte** Version betreibt, trägt mit `SOURCE_URL` in der `.env` die Adresse seines eigenen
Quellcodes ein.

Die mitgelieferten IBM-Plex-Schriften stehen unter der SIL Open Font License 1.1
([app/static/fonts/OFL-IBM-Plex.txt](app/static/fonts/OFL-IBM-Plex.txt)).

Sicherheitsprobleme: siehe [SECURITY.md](SECURITY.md) (englisch).

## Einschränkungen

- Kein klassischer Windows-Druckserver (Samba/Point and Print mit Treibern) –
  bewusst nur IPP ohne Treiber.
- Füllstände nur von Druckern, die sie per IPP oder SNMP melden.
- Raw-Warteschlangen eignen sich nicht für Windows-Clients mit dem IPP-Klassentreiber.
- CUPS 3 (ohne PPD-Dateien) wird unterstützt, sobald es in Debian stabil ist.
