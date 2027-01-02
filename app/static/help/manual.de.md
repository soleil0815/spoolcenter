# Spool Center – Handbuch

## Überblick

Spool Center ist ein Druckserver auf Basis von CUPS mit einer Weboberfläche, die sich angenehm bedienen lässt. Du gibst die Adresse eines Netzwerkdruckers ein, Spool Center liest Modell, Fächer, Duplex und Füllstände selbst aus, gibt die Warteschlange im Netz frei und erzeugt fertige Skripte, die die Drucker auf Windows-Rechnern einrichten. Macs, iPhones und iPads finden freigegebene Drucker über Bonjour/AirPrint von selbst.

Dieses Handbuch gibt es in der Weboberfläche unter **Hilfe** und als PDF (Knopf „Als PDF“ auf der Hilfeseite). Die Oberfläche gibt es auf Deutsch und Englisch; die Sprache stellst du unten in der Seitenleiste um.

![Drucker mit Füllständen, Freigabeschalter und der Adresse für Clients](img/printers-de.jpg)

**Die Seiten im Überblick:**

| Seite | Wofür |
|---|---|
| Drucker | Warteschlangen anlegen, ändern, freigeben, testen; Füllstände und Zustand |
| Aufträge | wartende und laufende Druckaufträge anhalten, fortsetzen, umleiten, abbrechen |
| Protokoll | wer hat wann von welchem Rechner wie viele Seiten gedruckt; Export als CSV |
| Verteilung | Skripte für Windows (Gruppenrichtlinie, Intune) und Hinweise für Mac/iPhone |
| Einstellungen | Adresse für Clients, Datenschutz, Passwort, Sicherung, Redundanz, Systemangaben |
| Hilfe | dieses Handbuch |

## Installation

**Voraussetzungen:** ein Linux-Server oder NAS mit Docker. Spool Center braucht das Host-Netzwerk (Bonjour und die Druckerabfrage funktionieren sonst nicht). Die Ports **631** (Drucken) und **8631** (Weboberfläche) müssen frei sein; in der Firewall TCP 631 und 8631 sowie UDP 5353 (Bonjour) öffnen. Die Images gibt es für `linux/amd64` und `linux/arm64`.

**Ressourcen** (gemessen in der automatischen Prüfung):

| | Bedarf |
|---|---|
| Arbeitsspeicher | rund 50 MB im Betrieb. Plane **256 MB** ein, besser **512 MB**: Beim Umwandeln großer Druckaufträge (Ghostscript) braucht CUPS kurzzeitig deutlich mehr. |
| Festplatte | Image rund **360 MB** (Download rund 120 MB). Der Datenordner `./data` bleibt klein – Datenbank, Druckerbeschreibungen und Protokolle zusammen wenige MB, mit vielen Aufträgen im Protokoll einige 10 MB (Dokumente selbst werden nach dem Druck nicht aufbewahrt). Dazu kommt Platz für wartende Druckaufträge: Halte **mindestens 1 GB frei**, die Diagnose warnt darunter. |
| Prozessor | jeder 64-Bit-Prozessor (x86-64 oder ARM64); im Leerlauf praktisch keine Last. |

**CUPS auf dem Server:** Ist CUPS schon installiert, muss es vollständig weg. Unter Debian/Ubuntu reicht es nicht, das Paket `cups` zu entfernen:

```sh
sudo apt remove cups-daemon cups-browsed
sudo systemctl disable --now cups.socket cups.service
```

**Bonjour auf dem Server:** Läuft auf dem Server schon ein `avahi-daemon` (viele Linux-Desktops, Synology mit eingeschaltetem Bonjour), setze `BONJOUR=host` in der `.env` und nimm in der `docker-compose.yml` das `#` vor der Zeile mit `/run/dbus` weg. Sonst konkurrieren zwei Bonjour-Dienste miteinander. Besser, wenn es geht: den avahi des Servers abschalten (`sudo systemctl disable --now avahi-daemon.socket avahi-daemon`) und `BONJOUR=true` lassen – mit der `/run/dbus`-Zeile ist root im Container auch root am System-D-Bus des Servers, eine Sicherheitslücke in CUPS würde so bis zum Server reichen.

**Installieren:** Auf dem Server werden nur `docker-compose.yml` und `.env` gebraucht:

```sh
mkdir spoolcenter && cd spoolcenter
curl -fsSLO https://raw.githubusercontent.com/soleil0815/spoolcenter/main/docker-compose.yml
curl -fsSL -o .env https://raw.githubusercontent.com/soleil0815/spoolcenter/main/.env.example
docker compose up -d
docker compose logs spoolcenter | grep "setup code"
```

**Ersteinrichtung:** `https://SERVER-IP:8631` öffnen (auch `http://` führt dorthin; der Browser warnt einmal vor dem selbst signierten Zertifikat, siehe *HTTPS-Zertifikat*), den Einrichtungscode aus dem Protokoll eingeben und das Admin-Konto anlegen. Der Code steht auch in `data/app/setup-code.txt` und wird ungültig, sobald das Admin-Konto angelegt ist. So kann niemand, der die Seite zufällig zuerst öffnet, sich selbst zum Admin machen.

**Updates:** `docker compose pull && docker compose up -d` – oder automatisch mit Dockhand oder Watchtower. Einstellungen, Drucker und Protokoll bleiben in `./data` erhalten.

**Versionen:** `latest` ist die neueste Version mit ihrem neuesten Sicherheitsupdate (empfohlen). `0.3` bleibt bei einer Minor-Version, `0.3.1` bei genau einem Release. Am Patchday (zweiter Dienstag im Monat) wird das neueste Release mit aktuellen Debian- und Python-Paketen neu gebaut und als `0.3.1-s1`, `-s2` … veröffentlicht – nur wenn sich etwas geändert hat. Änderungen stehen in der Datei `CHANGELOG.md` im Projekt.

### Mit Podman, ohne Root

Statt mit Docker läuft Spool Center auch mit Podman unter einem normalen Benutzer, als systemd-Dienst (Quadlet). Root im Container ist dann auf dem Server nur dieser Benutzer. Nötig ist Podman ab Version 4.4; geprüft wird mit Podman 5.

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

- **Port 631:** Normale Benutzer dürfen sonst nur Ports ab 1024 öffnen. Die Einstellung gilt für alle Benutzer des Servers und für alle Ports ab 631. Wer das nicht möchte, setzt `CUPS_PORT` auf einen Port ab 1024 (z. B. 6310) und leitet 631 in der Firewall des Servers dorthin um, z. B. mit nftables: `nft add rule ip nat prerouting tcp dport 631 redirect to :6310` (Tabelle `nat` mit Kette `prerouting` vorausgesetzt, auch für `ip6`). Beide Ports müssen offen sein: Bonjour und die Weboberfläche nennen dann 6310. In der Gruppenrichtlinie den **Druckport** passend eintragen.
- **Einstellungen:** in der Datei `spoolcenter.container` unter `[Container]` als Zeilen wie `Environment=TZ=Europe/Berlin`, mit denselben Namen wie in der `.env`. Danach `systemctl --user daemon-reload` und `systemctl --user restart spoolcenter`.
- **Updates:** `podman auto-update`, oder täglich von selbst mit `systemctl --user enable --now podman-auto-update.timer`.
- **Redundanz** geht so nicht: Die gemeinsame Adresse braucht Root an der Netzwerkkarte des Servers. Dafür Docker nehmen.
- **Ohne Host-Netzwerk** (`-p 631:631 -p 8631:8631`) laufen Drucken und Weboberfläche auch, aber Macs, iPhones und iPads finden die Drucker nicht von selbst.

## Drucker hinzufügen

![Drucker hinzufügen – Adresse eingeben, den Rest liest Spool Center aus](img/add-de.jpg)

1. Unter **Drucker** auf **Drucker hinzufügen** klicken.
2. Die IP-Adresse oder den Namen des Druckers eingeben, z. B. `192.168.1.50` oder `drucker1.firma.local`, und **Abfragen** klicken.
3. Spool Center fragt den Drucker per IPP ab und zeigt Modell, Farbe, Duplex und Papierzufuhren. Antwortet er nur auf Port 9100 (Rohdruck, z. B. ein Drucker am Router), wählst du einen Treiber nach Modell.
4. **Anzeigename** (so heißt der Drucker auf den Clients), **Warteschlangenname** (Teil der Adresse, ohne Leerzeichen) und **Standort** eintragen, Voreinstellungen wählen und **Anlegen** klicken.

**Im Netzwerk suchen:** Du kennst die Adresse nicht, oder es sind viele Drucker? Dann lass Spool Center suchen – im selben Fenster unter **Im Netzwerk suchen**.

1. Unter **Netze** steht schon das Netz, in dem der Server ist. Für ein anderes Subnetz, z. B. ein eigenes Druckernetz, trägst du es dort ein: `192.168.20.0/24`, einen Bereich wie `192.168.20.10-50`, oder mehrere mit Komma getrennt.
2. **Suchen** klicken. Gefundene Drucker erscheinen sofort, mit Modell, Adresse und Standort. Ein übliches Netz (`/24`) dauert ungefähr eine Viertelminute.
3. Beim gewünschten Drucker **Auswählen** klicken, Angaben prüfen, **Anlegen**. Danach bist du wieder in der Liste und kannst gleich den nächsten nehmen.

- **Schon eingerichtete Drucker** werden übersprungen; darunter steht, wie viele es sind.
- **Geprüft werden nur die Druckports** 631 (IPP) und 9100 (Rohdruck). Erst wenn einer davon offen ist, fragt Spool Center das Gerät per IPP oder SNMP (üblicherweise Community `public`, nur lesend, siehe *Druckerdaten und E-Mail*) nach Modell und Standort. An Port 9100 wird nie etwas gesendet, es kommt also kein Papier.
- **„Unbekanntes Gerät (Port 9100 offen)“** heißt: Das Gerät verrät nicht, was es ist. Das kann ein Drucker mit ausgeschaltetem SNMP sein, aber auch ein Server mit einem Überwachungsprogramm.
- **Andere Subnetze:** Router und Firewall müssen den Server dorthin lassen: TCP 631 und 9100, für das Modell älterer Drucker auch UDP 161.
- **Grenzen:** höchstens 4096 Adressen auf einmal (ein `/20`), nur private Netze und die eigenen Netze des Servers, nur IPv4. Drucker, die tief schlafen oder ausgeschaltet sind, findet die Suche nicht.

**Ohne Treiber (IPP Everywhere):** Moderne Drucker brauchen keinen Herstellertreiber. Spool Center wählt dann „treiberlos“ – das ist die beste Wahl, wenn der Drucker es kann. Manche Drucker liefern die dafür nötigen Angaben nur mit eingeschaltetem **AirPrint** (z. B. kleinere Lexmark-Modelle wie der MB2236adw, größere wie der XC9235 auch ohne). Spool Center prüft das schon beim **Abfragen**: Nur wenn dort „Treiberlos möglich“ steht, klappt es auch beim Anlegen; sonst schlägt es gleich einen **Treiber nach Modell** vor. Willst du es trotzdem treiberlos, schalte AirPrint in der Weboberfläche des Druckers ein – oder wähle unter **Treiber nach Modell** den Eintrag „…, driverless, cups-filters“ bzw. **PostScript**, das fast alle Laserdrucker können (siehe **Erfahrungen mit Druckermodellen**).

**Treiber nach Modell:** Für ältere Drucker lassen sich die installierten Treiber nach Modell durchsuchen, auch der HP-Treiber hpcups für praktisch alle HP-Drucker. Den Treiber kannst du später wechseln, ohne die Warteschlange neu anzulegen.

**Welcher Treiber?** Am besten treiberlos, wenn der Drucker es vollständig kann: Er meldet dann selbst Fächer, Duplex und Formate. Sonst ein Treiber nach Modell. **PostScript** (allgemein) ist die Notlösung: Er kennt keine Duplexeinheit und keine Fächer – Windows bietet für so einen Drucker kein beidseitiges Drucken an.

**Eine Warteschlange pro Fach:** Voreinstellungen (Fach, Format, Duplex, Farbe) gelten pro Warteschlange. Die Übersicht zeigt sie bei jedem Drucker unter **Standardwerte** – so siehst du ohne Bearbeiten, ob ein Drucker z. B. beidseitig oder schwarzweiß druckt. Steht ein Wert auf „Druckervorgabe“, erscheint dort, was der Treiber vorgibt. Für einen Drucker kannst du mehrere Warteschlangen anlegen, z. B. „Kyocera Fach 2 – Farbe – Duplex“ – über **Weitere Aktionen → Weitere Warteschlange für dieses Gerät …**.

**Freigabe:** Der Schalter **Im Netz freigegeben** macht die Warteschlange für die Clients sichtbar. Freigegebene Drucker kündigt Spool Center per Bonjour/AirPrint an. Nicht freigegebene Warteschlangen nehmen keine Aufträge aus dem Netz an.

**Füllstände:** Toner, Trommel usw. erscheinen als Balken, wenn der Drucker sie per IPP meldet. Spool Center fragt sie alle fünf Minuten ab (`POLL_INTERVAL` in der `.env`). Nach einem Tonerwechsel dauert es also bis zu fünf Minuten, sofort geht es mit **Weitere Aktionen → Füllstände jetzt abfragen**. **Drucker neu einlesen …** ist dafür nicht nötig.

**AD-Gruppen:** Beim Anlegen und unter **Bearbeiten …** lassen sich einem Drucker AD-Gruppen zuordnen. Leer heißt: Der Drucker ist für alle Rechner. Sonst richten ihn die Skripte unter **Verteilung** nur auf Rechnern ein, die in einer dieser Gruppen sind – siehe *Drucker nach AD-Gruppen verteilen*. Der Gruppenrichtlinien-Agent nutzt sie nur, wenn in der GPO **Zuordnung aus Spool Center** eingeschaltet ist; sonst zählt die Liste in der GPO (siehe *Verteilung per Gruppenrichtlinie*). Ist ein Dienstkonto eingerichtet (*Active Directory*), suchst du die Gruppen aus dem Verzeichnis aus, statt sie zu tippen.

**Suchen und Ansicht:** Über der Übersicht steht ein Suchfeld. Es sucht in Name, Warteschlange, Modell, Treiber, Standort, Adresse und AD-Gruppen; mehrere Wörter müssen alle vorkommen. Daneben wechselst du zwischen **Kacheln** und der kompakten **Liste** (eine Zeile je Drucker, mit Freigabe-Schalter und Menü); der Browser merkt sich die Wahl. Ohne eigene Wahl zeigt Spool Center bis fünf Drucker Kacheln, ab sechs die Liste. Bei mehr als 48 Kacheln bzw. 100 Zeilen wird geblättert.

**Druckermodell:** Steht bei jedem Drucker in der Übersicht. Spool Center fragt den Drucker danach; verrät er es nicht (z. B. ältere Geräte über Port 9100), nimmt es den Namen aus dem Treiber nach Modell. Passt beides nicht, trägst du das Modell unter **Bearbeiten …** selbst ein – ein leeres Feld heißt wieder automatisch. **Drucker neu einlesen …** ersetzt deinen Eintrag, wenn das Gerät sein Modell verrät.

**Weitere Aktionen** je Drucker: **Bearbeiten …** (Anzeigename, Warteschlangenname, Druckermodell, Standort, AD-Gruppen, Standardwerte, Treiber), **Testseite drucken**, **Anhalten** und **Fortsetzen**, **Keine Aufträge mehr annehmen**, **Füllstände jetzt abfragen**, **Drucker neu einlesen …**, alle Aufträge umleiten oder abbrechen, **Löschen …**. Ändert sich der Name eines Druckers, richtet das Windows-Skript ihn beim nächsten Lauf unter dem neuen Namen ein.

**Drucker getauscht:** Bekommt ein neues Gerät die Adresse des alten (anderes Modell, mehr Fächer …), wähle **Weitere Aktionen → Drucker neu einlesen …**. Treiberlose Warteschlangen fragen das Gerät neu ab, die übrigen bekommen eine frische Beschreibung ihres Treibers; Standardwerte, die es weiterhin gibt, bleiben erhalten. Danach die Windows-Skripte neu erzeugen und verteilen: Beim nächsten Lauf richten sie genau diesen Drucker auf den Rechnern einmal neu ein, damit Windows die neuen Fächer und Möglichkeiten kennt – eigene Einstellungen der Benutzer für diesen Drucker gehen dabei verloren. Dasselbe passiert, wenn du den Treiber eines Druckers wechselst.

**Warteschlangenname ändern:** CUPS kann Warteschlangen nicht umbenennen. Spool Center legt die Warteschlange deshalb unter dem neuen Namen mit derselben Adresse, Druckerbeschreibung und allen Standardwerten neu an, schiebt wartende Aufträge hinüber, übernimmt „angehalten“ und „nimmt keine Aufträge an“ und entfernt die alte. Vorlagen werden angepasst. Weil sich die Adresse `…/printers/NAME` ändert, die Windows-Skripte neu erzeugen – sie stellen den Drucker beim nächsten Lauf um. Macs und Rechner, auf denen der Drucker von Hand hinzugefügt wurde, fügen ihn neu hinzu.

## Drucker auf den Clients einrichten

| Client | So geht’s |
|---|---|
| Windows 10/11 | Skript aus **Verteilung** (Gruppenrichtlinie, Intune) oder von Hand: *Drucker hinzufügen → „Freigegebenen Drucker über den Namen auswählen“* mit der angezeigten Adresse `http://server:631/printers/NAME` |
| macOS, iPhone, iPad | finden freigegebene Drucker von selbst (Bonjour/AirPrint, gleiches Subnetz) – Macs auch per **Skript** aus **Verteilung** (siehe *Verteilung für den Mac*) |
| Linux | per Bonjour oder mit `ipp://server:631/printers/NAME` |

Die Adresse für die Clients steht bei jedem Drucker und lässt sich kopieren. Bonjour reicht nur bis zur Grenze des Subnetzes. In anderen VLANs oder im Gäste-WLAN fügst du die Drucker über ihre Adresse hinzu.

## Erfahrungen mit Druckermodellen

Was sich mit echten Geräten gezeigt hat – nur Erprobtes. Andere Modelle derselben Hersteller verhalten sich oft ähnlich, aber nicht zwingend gleich.

### Lexmark XC9235 (Farblaser)

**Treiberlos**, auch mit ausgeschaltetem AirPrint am Drucker. Fächer, Duplex, Formate und Farbe meldet der Drucker selbst.

### Lexmark MB2236adw (Schwarzweiß-Multifunktionsgerät)

- **Treiberlos** klappt nur mit eingeschaltetem AirPrint am Drucker. Ohne schlägt Spool Center beim Abfragen von selbst den Treiber nach Modell vor.
- Mit ausgeschaltetem AirPrint: **Treiber nach Modell**, Suche „MB2236“, Eintrag **„Lexmark MB2236adw, driverless, cups-filters“**. Damit gibt es Duplex unter Windows und am Mac.
- **PostScript** (allgemein) druckt auch, aber nur einseitig und ohne Fächerauswahl.

### HP LaserJet 1320 am Router (Fritzbox, Port 9100)

- Der Drucker kann kein IPP. Anschluss **Socket** (Port 9100), dazu **Treiber nach Modell**: Suche „1320“, Eintrag **„HP LaserJet 1320 Series, hpcups“**. Damit bietet Windows beidseitigen Druck an (lange und kurze Seite).
- **Mac:** Über Bonjour hinzugefügt, nimmt der Mac den allgemeinen PostScript-Treiber. Dann einmal unter *Systemeinstellungen → Drucker & Scanner → Drucker → Optionen & Füllstände → Optionen* die **Duplexeinheit** einschalten; danach steht „Doppelseitig“ im Druckdialog. Alternativ im Reiter **IP** hinzufügen: Adresse des Spool-Center-Servers, Protokoll **AirPrint**, Warteschlange `printers/NAME`. Dann übernimmt der Mac den Treiber von Spool Center, und Duplex ist gleich da. Am einfachsten geht das mit dem **Mac-Skript** aus *Verteilung*.
- **iPhone und iPad** drucken per AirPrint über Spool Center, obwohl der Drucker selbst kein AirPrint kann.

### AirPrint und IPP bei anderen Herstellern

Anders als oben stammt das aus den Unterlagen der Hersteller und ist nicht erprobt (Stand Dezember 2026).

Willst du nicht, dass sich die Drucker selbst im Netz ankündigen, zählt vor allem: **IPP bleibt an.** Darüber druckt Spool Center treiberlos und liest die Füllstände. Für die Ankündigung ist Bonjour (mDNS) zuständig, das darf aus sein.

| Hersteller | Was man in der Weboberfläche des Druckers findet |
|---|---|
| Lexmark | Laut Hersteller ist AirPrint aus, sobald IPP (Port 631) oder mDNS (Port 5353) aus ist. Dann nur mDNS ausschalten, nie IPP. |
| Xerox | Wie bei Lexmark: AirPrint endet, wenn IPP oder Bonjour aus ist. Nur Bonjour ausschalten. |
| Canon (imageRUNNER und ähnliche) | Getrennte Schalter: **Use AirPrint** und bei den IPP-Druckeinstellungen **Use IPP**. |
| Epson | Getrennte Schalter: **Enable AirPrint** und unter den Protokollen **Enable IPP**. |
| HP | Je nach Modell getrennte Einträge für AirPrint, Bonjour, IPP und IPPS. |
| Konica Minolta | Eigene Einstellungen für IPP, für das Annehmen von IPP-Aufträgen und für Bonjour. |

Namen und Menüs unterscheiden sich je nach Modell und Firmware. Welche Angaben ein Drucker bei ausgeschaltetem AirPrint noch liefert, beschreiben die Hersteller nicht. Deshalb: umstellen, dann in Spool Center **Abfragen**. Steht dort **Treiberlos möglich**, passt es. Sonst AirPrint wieder einschalten oder den vorgeschlagenen Treiber nehmen.

### Allgemein

- **Treiberliste:** Einträge mit „driverless“ erzeugt Spool Center aus den Angaben des Druckers – heruntergeladen wird nichts. Sie erscheinen deshalb **nur, wenn der Drucker eingeschaltet und erreichbar ist**. Nach dem Speichern liegt die Beschreibung fest in der Warteschlange, danach darf der Drucker auch aus sein. Feste Treiber wie hpcups oder PostScript stehen immer in der Liste. Herstellereigene Linux-Treiber (z. B. von Lexmark) sind bewusst nicht im Image – sie würden es stark vergrößern.
- **Treiber gewechselt:** Die Windows-Skripte neu erzeugen und laufen lassen. Sie richten den Drucker auf den Rechnern selbst neu ein, löschen musst du nichts. Ausnahme: Drucker, die von Hand hinzugefügt wurden (*Drucker hinzufügen* oder `Add-Printer`), fasst das Skript nicht an – die vorher entfernen.
- **Mac nach einem Treiberwechsel:** Der Mac merkt sich die alte Einrichtung. Den Drucker in den Systemeinstellungen löschen und neu hinzufügen.
- **Windows meldet „Der angegebene Drucker ist bereits vorhanden“**, obwohl es den Drucker nicht gibt: Der Warteschlange fehlten Hersteller und Modell in der Gerätekennung (betraf den allgemeinen PostScript-Treiber). Seit Version 0.7.1 ergänzt Spool Center sie selbst.

## Aufträge

Die Seite **Aufträge** zeigt alle wartenden und laufenden Druckaufträge und aktualisiert sich alle fünf Sekunden. Je Auftrag: **Anhalten**, **Fortsetzen**, **Umleiten …** (auf einen anderen Drucker, z. B. wenn einer klemmt) und **Abbrechen**.

## Protokoll

![Protokoll – wer hat wann von welchem Rechner wie viele Seiten gedruckt](img/log-de.jpg)

Das **Protokoll** zeigt abgeschlossene Aufträge: Zeit, Benutzer, Rechner (Name per DNS oder Bonjour), Drucker und Seiten. Das Suchfeld filtert nach Benutzer, Drucker oder Rechner; **Als CSV** exportiert das ganze Protokoll für eine Tabellenkalkulation.

**Aufbewahrung:** `JOB_HISTORY` in der `.env` (Standard `30d`, 30 Tage).

**Datenschutz:** Dokumentnamen sind standardmäßig ausgeblendet, denn sie können personenbezogene Daten enthalten. Unter **Einstellungen → Allgemein** lässt sich das ändern.

## Verteilung für Windows

![Verteilung – Drucker ankreuzen, Skript für Windows erhalten](img/deploy-de.jpg)

Die Druckerverteilung der Gruppenrichtlinien kennt keine IPP-Drucker. Spool Center erzeugt deshalb PowerShell-Skripte:

1. Unter **Verteilung → Windows: Skript** die Drucker ankreuzen, optional einen **Standarddrucker** wählen und unter **Weitere Optionen** **Nicht mehr enthaltene Drucker entfernen** einschalten.
2. **Skript erzeugen** klicken, das Skript herunterladen.
3. **Hauptskript (Computer):** als *Computer-Startskript* in die Gruppenrichtlinie (läuft als SYSTEM) oder als Intune-Plattformskript im Systemkontext – nicht als Anmeldeskript, es braucht Administratorrechte.
4. **Standarddrucker (Benutzer):** Der Standarddrucker ist unter Windows eine Einstellung pro Benutzer. Dieses zweite kleine Skript gehört als Anmeldeskript in die Benutzerkonfiguration. Der Drucker muss vorher vom Hauptskript eingerichtet sein.

**Verschlüsselt (IPPS):** Standardmäßig aus – die Rechner drucken dann über `http://server:631/…`, unverschlüsselt im eigenen Netz. Eingeschaltet drucken sie über `https://server:631/…`. Dafür braucht der Server ein **eigenes Zertifikat**, dem die Rechner vertrauen, z. B. aus eurer eigenen Zertifizierungsstelle, die per Gruppenrichtlinie verteilt ist (siehe *HTTPS-Zertifikat*); mit dem selbst signierten druckt Windows in der Regel nicht. Wer die Einstellung ändert, ändert die Adresse: Das neue Skript richtet die Drucker dann einmal neu ein.

**Vorlagen:** Zusammenstellungen lassen sich unter einem Namen speichern („Verwaltung“, „Labor“ …) und später wieder laden, ändern oder löschen.

**Was das Hauptskript tut:** Es richtet die Drucker für den ganzen Rechner als IPP-Drucker mit dem eingebauten IPP-Klassentreiber ein. Es darf bei jedem Start laufen: Vorhandenes bleibt unverändert – auch die Einstellungen, die Benutzer selbst gemacht haben. Neu eingerichtet wird ein Drucker nur, wenn sich seine Adresse geändert hat oder er auf dem Server neu eingelesen bzw. sein Treiber gewechselt wurde; ein eigener Drucker, den jemand entfernt hat, wird wieder eingerichtet.

**Eigene Drucker erkennen:** Das Skript merkt sich „seine“ Drucker in der Registry unter `HKLM\SOFTWARE\SpoolCenter\Printers\<Name>` (Wert `Entry` = Kennung, Adresse und – nach einem Neueinlesen – die Version des Druckers). Andere Drucker mit gleichem Namen fasst es nie an, und „Nicht mehr enthaltene Drucker entfernen“ löscht nur Spool-Center-Drucker dieses Servers.

**Protokoll auf dem Client:** `%ProgramData%\SpoolCenter\verteilung.log` (`deployment.log` bei Skripten, die auf Englisch erzeugt wurden).

**Gehärtete PowerShell:** Die Skripte nutzen keine Drucker-Cmdlets, keine COM-Objekte und keine .NET-Aufrufe – außer `[adsisearcher]` für die AD-Gruppen, das auch im eingeschränkten Sprachmodus (*Constrained Language Mode*, z. B. unter AppLocker oder App Control) erlaubt ist. Drucker lesen, anlegen und entfernen sie über die CIM-Klassen `Win32_Printer` und `MSFT_Printer` und hinterlassen so keine Warnungen (Ereignis 4104) im PowerShell-Protokoll. Bei der Ausführungsrichtlinie `AllSigned` die Skripte mit dem eigenen Codesignatur-Zertifikat signieren. Die Skripte werden in der Sprache der Weboberfläche erzeugt und als UTF-8 mit BOM gespeichert, damit Windows PowerShell 5.1 Umlaute richtig liest.

## Verteilung für den Mac

Unter **Verteilung → Mac: Skript** funktioniert alles wie bei Windows: Vorlage laden oder Drucker ankreuzen, optional **Standarddrucker**, **Nicht mehr enthaltene Drucker entfernen** und **Verschlüsselt (IPPS)**, dann **Skript erzeugen** und herunterladen (`spoolcenter-NAME.sh`). Vorlagen gelten für Windows und Mac gemeinsam.

- **Starten:** im Terminal `sudo sh spoolcenter-NAME.sh` – oder als Skript in der MDM-Lösung (Jamf, Intune, Mosyle …), dort läuft es als root. Es ist in POSIX sh geschrieben und läuft auf jedem macOS.
- **Was es tut:** Es richtet die Drucker für alle Benutzer des Macs ein, mit `lpadmin -m everywhere`. Der Mac fragt dabei die Warteschlange in Spool Center, was sie kann – Duplex, Fächer, Formate – genau wie beim Hinzufügen über den IP-Reiter mit AirPrint. So bekommt auch ein Drucker mit Treiber nach Modell (z. B. der HP LaserJet 1320) am Mac beidseitigen Druck, ohne Umweg über den allgemeinen PostScript-Treiber.
- **Beliebig oft:** Vorhandenes bleibt. Neu eingerichtet wird ein Drucker, wenn sich seine Adresse ändert oder er auf dem Server neu eingelesen bzw. sein Treiber gewechselt wurde; ein entfernter Drucker kommt wieder.
- **Eigene Drucker erkennen:** Die Drucker heißen intern `SpoolCenter-WARTESCHLANGE`; das Skript merkt sich seine unter `/Library/Application Support/SpoolCenter/printers`. Andere Drucker fasst es nie an, und „Nicht mehr enthaltene Drucker entfernen“ löscht nur Spool-Center-Drucker dieses Servers.
- **Standarddrucker:** wird für den ganzen Mac gesetzt. Steht der Mac unter *Systemeinstellungen → Drucker & Scanner → Standarddrucker* auf **Zuletzt verwendeter Drucker**, würde er den Standarddrucker übergehen; das Skript schaltet diese Einstellung deshalb aus. Das macht es bei jedem Benutzer nur einmal je Standarddrucker: Wer danach selbst etwas anderes wählt, behält seine Wahl. Offene Programme und die Systemeinstellungen zeigen die Änderung unter Umständen erst nach dem Neustart des Programms.
- **Protokoll:** `/Library/Logs/SpoolCenter/verteilung.log` (`deployment.log` bei Skripten, die auf Englisch erzeugt wurden).
- **iPhone und iPad** brauchen nichts davon: Sie finden freigegebene Drucker per AirPrint von selbst.

## Drucker nach AD-Gruppen verteilen

Mit vielen Druckern will man nicht für jede Abteilung ein eigenes Skript und eine eigene Gruppenrichtlinie pflegen. Deshalb kann **ein** Skript alle Drucker enthalten, und jeder Rechner holt sich nur die, die für ihn gedacht sind – wie die Zielgruppenadressierung der Gruppenrichtlinien-Einstellungen, die es für IPP-Drucker nicht gibt.

1. **Gruppen anlegen:** in Active Directory Sicherheitsgruppen für Computer, z. B. eine je Abteilung (`GG-Drucker-Labor`) oder eine je Drucker nach eurem Namensschema (`G93DD001`). Die Rechner – nicht die Benutzer – werden Mitglied; verschachtelte Gruppen zählen mit.
2. **Beim Drucker eintragen:** unter **Bearbeiten …** im Feld **AD-Gruppen**, mehrere durch Kommas. Gemeint ist der Gruppenname ohne Domäne (*Prä-Windows-2000-Name*). Leer bleibt der Drucker für alle Rechner.
3. **Ein Skript für alle:** unter **Verteilung** alle Drucker ankreuzen (das Kästchen im Tabellenkopf hakt alle angezeigten auf einmal an; mit dem Filterfeld lässt sich die Liste vorher eingrenzen), Skript erzeugen und **eine** Gruppenrichtlinie damit, z. B. an der Domäne oder der Rechner-OU – ohne Sicherheitsfilterung. Wer welche Drucker bekommt, regelt ab dann nur noch die Gruppenmitgliedschaft.

**Was das Skript bei jedem Lauf tut:**

- Es fragt beim Domänencontroller, in welchen Gruppen das **Computerkonto** ist, verschachtelte eingeschlossen. Weil es jedes Mal neu fragt, braucht es nach einer Änderung der Mitgliedschaft keinen Neustart vorher – der nächste Lauf genügt.
- Drucker ohne AD-Gruppen bekommt jeder Rechner. Drucker mit AD-Gruppen nur ein Rechner, der in mindestens einer davon ist (Groß-/Kleinschreibung egal).
- Ist der Rechner in keiner der Gruppen mehr, entfernt das Skript den Drucker – aber nur einen Drucker, den es selbst eingerichtet hat.
- **Kein Domänencontroller erreichbar** (z. B. Laptop, VPN noch nicht verbunden): Das Skript nimmt die Gruppen vom letzten erfolgreichen Lauf (gespeichert unter `HKLM\SOFTWARE\SpoolCenter`, Wert `ComputerGroups`, bzw. am Mac in `/Library/Application Support/SpoolCenter/computer-groups`) und **entfernt nichts** wegen Gruppen. Gab es noch keinen erfolgreichen Lauf, richtet es vorerst nur die Drucker ohne AD-Gruppen ein.
- Die primäre Gruppe des Computerkontos (*Domänencomputer*) zählt nicht. Für „alle Rechner“ lässt du das Feld einfach leer.

**Rechner außerhalb der Domäne** (nur Entra ID / Intune, Macs nur per MDM) haben keine AD-Gruppen. Sie bekommen deshalb nur die Drucker ohne AD-Gruppen – so landen nie versehentlich alle Drucker auf einem Gerät. Wer dort mit eigenen Gruppen in Intune bzw. der MDM-Lösung verteilt, schaltet bei der Verteilung **Rechner außerhalb der Domäne bekommen alle Drucker** ein und weist das Skript dort nur den passenden Geräten zu, z. B. ein Skript je Drucker oder Abteilung. Die Einstellung wird mit der Vorlage gespeichert.

**Macs in der Domäne:** Ein an Active Directory gebundener Mac fragt die Gruppen seines Computerkontos mit `dscl` ab (über `memberOf`, verschachtelte Gruppen eingeschlossen) und verhält sich sonst genau wie Windows.

**Erst testen:** Beide Skripte haben einen Prüfmodus, der nichts verändert und keine Administratorrechte braucht. Er zeigt die Gruppen des Rechners und, was das Skript tun würde:

```sh
powershell -File spoolcenter-NAME.ps1 -Check        # Windows (heruntergeladene Datei ggf. vorher mit Unblock-File freigeben)
sh spoolcenter-NAME.sh --check                      # Mac
```

**Hinweise:** Unter Windows sucht das Skript die Gruppen in der Domäne des Rechners; Gruppen aus anderen Domänen eines Forests zählen nicht. Der **Standarddrucker** sollte ein Drucker sein, den alle Empfänger des Skripts bekommen – sonst meldet das Benutzerskript auf Rechnern ohne diesen Drucker, dass es ihn nicht gibt. Im Protokoll auf dem Client steht bei jedem Drucker, ob er zugewiesen ist („NICHT ZUGEWIESEN: … (AD-Gruppen: …)“).

## Verteilung per Gruppenrichtlinie

Wie früher die Druckerverteilung der Gruppenrichtlinien-Einstellungen, nur für IPP-Drucker: Du lädst **einmal** eine administrative Vorlage (ADMX) und einen festen **Agenten** herunter. Danach pflegst du nur noch Drucker in Spool Center und Zuweisungen in der Gruppenrichtlinie – kein Skript muss neu erzeugt oder verteilt werden, wenn Drucker dazukommen oder wegfallen.

![Verteilung → Windows: Gruppenrichtlinie – Vorlage und Agent, Warteschlangennamen für die GPO](img/gpo-page-de.jpg)

**Einmal einrichten:**

1. Unter **Verteilung → Windows: Gruppenrichtlinie** **Vorlage und Agent (ZIP)** herunterladen (oder von der Release-Seite auf GitHub). Die Vorlage enthält immer Deutsch und Englisch; die Gruppenrichtlinienverwaltung zeigt die Sprache des jeweiligen Admins. Die ZIP aus Spool Center kommt in der Sprache der Oberfläche – davon hängen nur die Meldungen des Agenten und die Lies-mich-Datei ab.
2. Den Ordner `PolicyDefinitions` aus der ZIP mit beiden Sprachordnern (`de-DE`, `en-US`) in den zentralen Speicher der Domäne kopieren: `\\firma.local\SYSVOL\firma.local\Policies\PolicyDefinitions`.
3. `spoolcenter-agent.ps1` in eine Freigabe legen, die alle Rechner lesen dürfen, z. B. `\\firma.local\NETLOGON\SpoolCenter\spoolcenter-agent.ps1`.
4. Den Agenten in einer GPO, die für die Rechner gilt, starten lassen – **immer unter Computerkonfiguration und als SYSTEM**, nie als Anmeldeskript. Für Rechner, die immer im Haus sind, reicht das **Startskript**, für Laptops mit VPN nimm die **sofortige Aufgabe**; beides in derselben GPO schadet nicht. Wie das genau geht, steht unten unter *Agent starten*.
5. **Computerkonfiguration → Richtlinien → Administrative Vorlagen → Spool Center → Spool-Center-Server**: aktivieren und die Adresse eintragen, auf die die Rechner drucken – am besten den vollständigen Namen (`druck.firma.local`), bei Redundanz den gemeinsamen Namen. Druckst du verschlüsselt, muss der Name zum Zertifikat passen.

**Drucker zuweisen** – **Spool Center → Drucker**: links der **Warteschlangenname** (steht unter Verteilung in der Tabelle), rechts **AD-Gruppen**, durch Kommas getrennt. Ein Rechner bekommt den Drucker, wenn sein Computerkonto in einer der Gruppen ist, verschachtelte Gruppen eingeschlossen. Rechts leer: Jeder Rechner im Wirkungsbereich dieser GPO bekommt den Drucker – wer das ist, legst du über die Verknüpfung der GPO fest (OU, Sicherheitsfilterung). **Es zählt nur diese Liste;** die AD-Gruppen, die in Spool Center bei den Druckern stehen, spielen dafür keine Rolle. Die Listen mehrerer GPOs werden **zusammengeführt** – eine GPO je Abteilung, Mandant oder Admin ist kein Problem. Steht dieselbe Warteschlange in zwei GPOs, gilt die zuletzt angewendete.

**Entweder – oder: wo die Zuordnung steht.** Welche AD-Gruppe welchen Drucker bekommt, pflegst du an **einer** Stelle. Kurz gesagt:

- **Haken aus** (Standard, empfohlen): Du trägst in der GPO unter **Drucker** ein, welcher Drucker an welche AD-Gruppe geht. Das Feld **AD-Gruppen** beim Drucker in Spool Center ist für die Gruppenrichtlinie dann **egal** – du kannst es leer lassen oder ausfüllen, der Agent schaut nicht hinein. (Es gilt nur für die Skripte unter *Verteilung für Windows* und *für den Mac*.)
- **Haken an:** Du trägst die AD-Gruppen in Spool Center beim Drucker ein und lässt die Liste **Drucker** in der GPO leer. Was trotzdem in der Liste steht, wird nicht verwendet.

Im Vergleich:

| | Liste in der GPO (empfohlen) | Zuordnung aus Spool Center |
|---|---|---|
| Einstellen | **Drucker**: Warteschlange → AD-Gruppen | In **Spool-Center-Server** **Zuordnung aus Spool Center statt der Liste „Drucker“** anhaken; die Gruppen stehen in Spool Center beim Drucker (**Bearbeiten …**) |
| Welche Drucker | Nur die in der Liste | Jeder in Spool Center freigegebene Drucker |
| Ohne AD-Gruppe | Jeder Rechner der GPO | Jeder Rechner der GPO – auch ein neu freigegebener Drucker, dem noch niemand eine Gruppe gegeben hat |
| Gut für | Gruppenrichtlinien-Admins, mehrere GPOs je Abteilung oder Mandant | Wer alles in Spool Center pflegen will, auch für das Skript aus *Verteilung für Windows* |

Ist der Haken gesetzt, wird die Liste **nicht** verwendet (das Protokoll des Agenten weist darauf hin); ist er aus, werden die AD-Gruppen aus Spool Center nicht verwendet. **Alle Drucker an alle Rechner:** Liste mit allen Warteschlangen und leerer rechter Seite – oder Haken setzen und in Spool Center keine AD-Gruppen eintragen.

**Standarddrucker:** **Benutzerkonfiguration → … → Spool Center → Standarddrucker**: der Warteschlangenname. Er wird bei jeder Anmeldung gesetzt, und ab Agent-Version 4 auch gleich, nachdem der Agent einen Drucker eingerichtet hat – praktisch etwa am Arztplatz mit Laser-, Nadel- und Etikettendrucker. Der Drucker muss dem Rechner zugewiesen sein.

**Was der Agent tut:**

- Beim ersten Lauf kopiert er sich nach `%ProgramFiles%\Spool Center` (dort dürfen nur Administratoren schreiben) und legt zwei geplante Aufgaben unter **Aufgabenplanung → Spool Center** an: **Printers** läuft als SYSTEM beim Start und dann alle 30 Minuten (einstellbar unter **Intervall**), **Default printer** bei jeder Anmeldung im Kontext des Benutzers. Eine neue Agent-Version in der Freigabe übernimmt er beim nächsten Lauf aus der GPO (Startskript oder sofortige Aufgabe) von selbst.
- Bei jedem Lauf liest er die Richtlinie, holt sich von Spool Center die freigegebenen Drucker (`http://SERVER:8631/deploy/printers.json`: Anzeigename, Standort, Version, AD-Gruppen) und fragt die AD-Gruppen des Computerkontos ab. Was zugewiesen ist, richtet er ein; was er selbst eingerichtet hat und nicht mehr zugewiesen ist, entfernt er. Ein Rechner, den du in eine Gruppe aufnimmst oder aus ihr nimmst, bekommt bzw. verliert den Drucker spätestens nach der nächsten Aktualisierung der Gruppenrichtlinie plus dem Intervall – ohne Neustart.
- **Ohne Richtlinie passiert nichts;** wird die GPO entfernt, entfernt er seine Drucker. Ohne Domänencontroller (z. B. VPN noch nicht verbunden) nimmt er die zuletzt bekannten Gruppen und entfernt wegen Gruppen nichts. Ist Spool Center nicht erreichbar, nimmt er die zuletzt geholte Liste und entfernt nichts, was der Server sagen müsste.
- Drucker, die schon das Skript aus *Verteilung für Windows* eingerichtet hat, **übernimmt** er; andere Drucker mit gleichem Namen fasst er nie an.
- Protokoll: `%SystemRoot%\Logs\SpoolCenter\agent.log`. Testen ohne Änderungen, in einer PowerShell als Administrator: `powershell -ExecutionPolicy Bypass -File \\firma.local\NETLOGON\SpoolCenter\spoolcenter-agent.ps1 -Check` – zeigt die Richtlinie, die Drucker auf dem Server, die AD-Gruppen des Rechners und was er tun würde. Sofort richtig ausführen: in der Aufgabenplanung unter **Spool Center** die Aufgabe **Printers** mit rechts anklicken → **Ausführen**. Alles wieder entfernen (Drucker des Agenten, Aufgaben, Dateien): `-Uninstall` als Administrator.

**Weitere Einstellungen in Spool-Center-Server:** **Druckport** (meist 631), **Verschlüsselt (IPPS)** – braucht ein Zertifikat, dem die Rechner vertrauen; der Agent prüft das ab Version 4 vor dem Umstellen und lässt den alten Drucker sonst stehen –, **Adresse der Druckerliste**, falls Spool Center nicht unter `http://SERVER:8631` erreichbar ist (z. B. hinter einem Reverse Proxy).

**Die Druckerliste** ist ohne Anmeldung und auch über unverschlüsseltes HTTP abrufbar, damit die Rechner sie auch mit einem selbst signierten Zertifikat lesen. Sie enthält nur freigegebene Drucker – dieselben, die CUPS ohnehin im Netz zeigt – und deren AD-Gruppen. Die Adresse eines Druckers baut der Agent aus der Richtlinie zusammen, die Liste kann ihn also nicht auf einen fremden Server umleiten. Über diese unverschlüsselte Verbindung beantwortet Spool Center nichts anderes.

**Hinweise:** Der Agent nutzt nur, was auch im eingeschränkten Sprachmodus (AppLocker, App Control) erlaubt ist. Bei der Ausführungsrichtlinie `AllSigned` den Agenten mit dem eigenen Codesignatur-Zertifikat signieren. Ob Windows Werte einer zusammengeführten Liste wieder entfernt, wenn eine GPO nicht mehr gilt, unbedingt einmal in der eigenen Domäne prüfen (`gpupdate /force`, dann `-Check`).

### Agent starten

**Startskript** (Rechner im Haus): **Computerkonfiguration → Richtlinien → Windows-Einstellungen → Skripts → Starten**, Reiter **PowerShell-Skripts**, **Hinzufügen** und den Pfad aus Schritt 3. Es läuft beim Hochfahren als SYSTEM – aber nur, wenn der Rechner dann schon die Domäne erreicht.

**Sofortige Aufgabe** (Laptops, VPN): Beim Hochfahren steht das VPN meist noch nicht, das Startskript läuft dann nicht. Einstellungen der Gruppenrichtlinie werden dagegen auch bei der Aktualisierung im Hintergrund angewendet (etwa alle 90 Minuten), also auch, sobald das VPN steht. **Computerkonfiguration → Einstellungen → Systemsteuerungseinstellungen → Geplante Aufgaben**, **Neu → Sofortige Aufgabe (mindestens Windows 7)**:

| Reiter | Einstellung |
|---|---|
| Allgemein | **Aktion:** Aktualisieren. **Name:** z. B. `Spool Center`. **Benutzerkonto:** über **Benutzer oder Gruppe ändern** `SYSTEM` eintragen, sodass `NT-AUTORITÄT\SYSTEM` dasteht – nicht `%LogonDomain%\%LogonUser%`, sonst läuft der Agent als angemeldeter Benutzer und darf nichts einrichten. **Mit höchsten Privilegien ausführen** anhaken. **Konfigurieren für:** Windows 7 oder neuer. |
| Aktionen | **Neu → Programm starten.** Programm: `powershell.exe`. Argumente: `-NoProfile -ExecutionPolicy Bypass -File "\\firma.local\NETLOGON\SpoolCenter\spoolcenter-agent.ps1"` |
| Bedingungen | **Aufgabe nur starten, falls Computer im Netzbetrieb ausgeführt wird** ausschalten – sonst läuft sie auf Laptops im Akkubetrieb nicht. Die Leerlauf-Bedingungen bleiben aus. |
| Einstellungen | Die Standardwerte lassen. |
| Gemeinsam | **Einmalig anwenden und nicht erneut anwenden** *nicht* anhaken. Dann läuft der Agent bei jeder Aktualisierung der Gruppenrichtlinie und übernimmt so auch eine neue Agent-Version aus der Freigabe. |

Ist der Agent einmal gelaufen, legt er seine eigene Aufgabe an (alle 30 Minuten) und arbeitet weiter, auch wenn der Rechner die Domäne gerade nicht erreicht. `-ExecutionPolicy Bypass` braucht es, weil Windows-Clients unsignierte Skripte sonst nicht starten. Legt eine Gruppenrichtlinie die Ausführungsrichtlinie fest (etwa `AllSigned`), gilt sie trotzdem – dann den Agenten signieren.

**Prüfen:** `gpupdate /force`, dann in der Aufgabenplanung nachsehen, ob unter **Spool Center** die Aufgabe **Printers** angelegt ist, und ins Protokoll schauen. Kommt kein Drucker, den Agenten mit `-Check` starten (siehe oben).

### Windows-Server und Windows 10

Der Agent richtet Drucker auch auf Windows-Servern ein. Welche Windows-Versionen geprüft sind:

| Windows | Stand |
|---|---|
| Windows 11, Windows Server 2025 und 2022 | **Geprüft:** einrichten, drucken, Adresse wechseln, entfernen – die Server bei jeder Änderung automatisch, Windows 11 von Hand |
| Windows 10 ab Version 21H2, auch LTSC 2021 | **Geprüft von Hand** (LTSC 2021, mit aktuellen Windows-Updates): einrichten, beidseitiger Druck wird angeboten |
| Älter, z. B. Windows Server 2019 und Windows 10 LTSC 2019 | **Nicht unterstützt.** Der Agent versucht es trotzdem über einen älteren Weg, siehe unten |

Vor dem Verteilen an viele Rechner den Agenten auf je einem Rechner pro Windows-Version ausprobieren.

- **Windows Server 2022, Windows 10:** Agent-Version 6 oder neuer verwenden. Ältere Versionen melden dort einen Fehler, weil Windows dem Drucker zunächst einen eigenen Namen gibt. Zusätzliche Features braucht es normalerweise nicht. Liegt auf dem Server ein zweites, neueres Paket des „Microsoft IPP Class Driver“, kann Windows den Drucker nicht selbst fertig einrichten (Ereignis 215 mit `0x80070002`); der Agent nimmt dann den Treiber, der schon installiert ist. Das dauert beim ersten Drucker knapp eine Minute, danach wenige Sekunden.
- **Windows 10 ohne aktuelle Updates:** Ein alter Stand kennt den normalen Weg noch nicht. Der Agent richtet die Drucker dann über den älteren Internet-Anschluss ein, ohne beidseitigen Druck, und schreibt einen Hinweis ins Protokoll. Nach den Windows-Updates stellt er sie ab Version 7 selbst um (`UMGESTELLT` im Protokoll). Der bisherige Drucker bleibt dabei, bis der neue steht.
- **Windows Server 2019:** Dieses System kann Drucker nicht über ihre IPP-Adresse einrichten. Der Agent versucht es dort über den älteren Internet-Anschluss von Windows und schreibt einen Hinweis ins Protokoll. Dafür muss der Internetdruck-Client installiert sein, in einer PowerShell als Administrator:

```
Install-WindowsFeature Internet-Print-Client        # danach den Server neu starten
```

  Auf diesem Weg liest Windows nicht aus, was der Drucker kann: Beidseitiger Druck fehlt in der Regel. Auf Server 2019 selbst ist er nicht getestet, also dort erst mit einem Drucker ausprobieren. Auf neueren Systemen ist er nur der letzte Ausweg. Den normalen Weg versucht der Agent dort nach jedem Windows-Update einmal von selbst. Sofort geht es, wenn du den Drucker in den Einstellungen löschst und den Agenten startest.
- **Domänencontroller:** Dort den Dienst **Druckwarteschlange** aus Sicherheitsgründen besser ausgeschaltet lassen und keine Drucker verteilen.

**Gut zu wissen:** Bevor der Agent einen Drucker entfernt oder erneuert, startet er den Dienst **Druckwarteschlange** kurz neu. Ohne das behält Windows Reste und lässt den Drucker danach nicht mehr einrichten. Vorher wartet er bis zu 30 Sekunden auf laufende Druckaufträge. Im normalen Betrieb, wenn sich nichts ändert, startet er nichts neu.

### Rechner nur in Entra ID (Intune, ohne Active Directory)

- **Hybrid** – die Rechner sind im Active Directory **und** in Entra ID: Alles geht wie oben beschrieben, mit GPO und NETLOGON.
- **Nur Entra ID:** Es gibt keine Gruppenrichtlinien, kein SYSVOL und kein NETLOGON. Der einfache Weg ist das **Skript** unter **Verteilung → Windows: Skript** als Intune-Plattformskript (siehe *Verteilung für Windows*).

Auch der Agent müsste sich über Intune nutzen lassen. **Dieser Weg ist noch nicht getestet** – bitte zuerst an einem einzelnen Rechner ausprobieren:

1. Die Vorlage in Intune importieren: **Geräte → Konfiguration → ADMX importieren**, `SpoolCenter.admx` und dazu `SpoolCenter.adml` aus dem Ordner `en-US`. Danach ein Profil mit der Vorlage anlegen und **Spool-Center-Server** und **Drucker** ausfüllen.
2. `spoolcenter-agent.ps1` als Plattformskript zuweisen: *Skript mit den Anmeldeinformationen des angemeldeten Benutzers ausführen* = **Nein** (dann läuft es als SYSTEM), *Skript in 64-Bit-PowerShell-Host ausführen* = **Ja**. Es läuft einmal, richtet sich ein und legt seine eigene Aufgabe an; ab dann läuft der Agent von selbst. Eine neue Agent-Version lädst du in Intune als geändertes Skript hoch.
3. In der Liste **Drucker** die rechte Seite **leer** lassen: Diese Rechner haben keine AD-Gruppen, Drucker mit AD-Gruppe bekommen sie nicht. Wer welchen Drucker bekommt, steuerst du über die Zuweisung des Profils an Gruppen in Entra ID.

Das Skript nicht von einer Freigabe starten: Als SYSTEM kommt ein Rechner, der nur in Entra ID ist, in der Regel nicht darauf. Der Server mit Spool Center muss nicht in Entra ID sein – die Rechner müssen ihn nur im Netz oder per VPN erreichen (Ports 631 und 8631).

## Einstellungen

Die Einstellungen sind in Reiter aufgeteilt: **Allgemein**, **Anmeldung und API** (Admin-Passwort, OpenID Connect, API-Token), **Active Directory**, **HTTPS-Zertifikat**, **Redundanz**, **Überwachung** (SNMP und E-Mail), **Datenschutz** sowie **Sicherung und Diagnose**. Die ersten drei der folgenden Punkte stehen unter **Allgemein**.

**Adresse des Servers für Clients:** Hostname oder IP, unter der Windows-Rechner und Macs diesen Server erreichen. Sie steht in den Druckeradressen und in den Skripten für Windows und Mac. Leer bedeutet: die Adresse aus dem Browser – bzw. mit Redundanz die gemeinsame Adresse.

**Dokumentnamen in Aufträgen und Protokoll ausblenden:** blendet Dokumentnamen in Aufträgen und Protokoll aus (Standard: an).

**Nur verschlüsselt drucken (IPPS):** Eingeschaltet haben alle Druckeradressen `https://`, und der Druckport 631 weist alles Unverschlüsselte ab. Ausgeschaltet haben sie `http://`, verschlüsselt drucken ist dann erlaubt, aber nicht Pflicht. **Neue Installationen** schalten es von selbst ein, sobald ein eigenes Zertifikat hinterlegt ist. **Bestehende Installationen** bleiben nach dem Update, wie sie waren. So gehst du vor: Zuerst ein eigenes Zertifikat hinterlegen, dem die Rechner vertrauen (*HTTPS-Zertifikat*); Spool Center bietet die Umstellung danach gleich an. Mit dem selbst signierten Zertifikat können Windows-Rechner nicht verschlüsselt drucken. Rechner mit dem Gruppenrichtlinien-Agenten ab Version 4 stellen sich beim nächsten Lauf selbst um; bis dahin drucken sie nicht. **Verschlüsselt (IPPS)** in der Richtlinie am besten auf „Nein“ lassen, dann entscheidet allein dieser Schalter; steht es dort auf „Ja“, nimmt der Agent immer `https://`. Agenten vor Version 4 brauchen die Einstellung in der Richtlinie. Außerdem Skripte für Windows und Mac neu erzeugen und verteilen. iPhones, iPads und Macs, die den Drucker über Bonjour gefunden haben, drucken ohnehin verschlüsselt.

**Neue Version:** Spool Center schaut einmal am Tag bei GitHub nach, ob es eine neuere Version gibt – praktisch, wenn du statt `latest` eine feste Version eingetragen hast. Gibt es eine, steht der Hinweis unten in der Seitenleiste neben der Versionsnummer und führt zu den Änderungen; war seit deiner Version ein Sicherheitsupdate dabei, ist er rot. Unter **Einstellungen → Allgemein → System** siehst du, wann zuletzt geprüft wurde, und mit **Jetzt prüfen** schaust du sofort nach. Aktualisieren musst du selbst: bei einer festen Version zuerst die neue Nummer in der `docker-compose.yml` eintragen, dann `docker compose pull && docker compose up -d`. Über deinen Server wird dabei nichts übertragen; GitHub sieht nur seine Internetadresse. Darf der Server nicht ins Internet, bleibt der Hinweis einfach weg.

**Lokales Admin-Passwort:** Das lokale Admin-Konto gibt es immer, auch mit Active Directory – als Notfallzugang. Nach einer Passwortänderung werden alle anderen Sitzungen abgemeldet.

**Neues:** Nach einem Update zeigt Spool Center jedem Admin einmal, was sich geändert hat und was zu tun ist. Später steht das unter **Neues** neben der Versionsnummer links unten.

**HTTPS-Zertifikat:** siehe unten. **Sicherung** und **Redundanz** haben eigene Kapitel. Unter **System** stehen Version, Ports, Abfrageintervall und der Zustand von Active Directory.

**Einstellungen in der `.env`:** Was den Start des Containers betrifft, steht in der `.env`. Alle Werte mit Erklärung stehen in `.env.example`; nach einer Änderung `docker compose up -d`.

| Variable | Standard | Bedeutung |
|---|---|---|
| `WEB_PORT` | 8631 | Port der Weboberfläche |
| `CUPS_PORT` | 631 | Druckport für die Clients |
| `BONJOUR` | true | `true` (eigenes avahi), `host` (avahi des Servers) oder `false` |
| `ALLOW_FROM` | all | wer drucken darf, z. B. `192.168.10.0/24` |
| `JOB_HISTORY` | 30d | Aufbewahrung des Protokolls |
| `PAPER_SIZE` | a4 | Standardpapier für neue Warteschlangen (`a4`, `letter`, leer) |
| `POLL_INTERVAL` | 300 | Abfrage der Füllstände in Sekunden |
| `WEB_HTTPS` | true | HTTPS auf dem Webport; `false` nur hinter einem Reverse Proxy, der TLS macht |
| `TRUST_PROXY` | false | hinter einem Reverse Proxy auf `true` setzen |
| `CONFIG_FILE` | leer | Konfigurationsdatei, siehe *Einrichtung aus einer Datei* |
| `LDAP_*` | leer | Active Directory, siehe unten |

## HTTPS-Zertifikat

Die Weboberfläche läuft auf Port 8631 mit HTTPS. Wer `http://` eintippt, wird auf demselben Port zu `https://` umgeleitet. Einen Reverse Proxy brauchst du dafür nicht.

**Selbst signiert:** Bis du ein eigenes Zertifikat hinterlegst, erstellt Spool Center selbst eins – für den Namen und die Adressen des Servers – und erneuert es beim Start des Containers, wenn es noch weniger als 30 Tage gilt (es gilt 825 Tage – ein Neustart innerhalb von zwei Jahren reicht also). Der Browser warnt einmal davor; danach kannst du die Ausnahme bestätigen.

**Eigenes Zertifikat:** Unter **Einstellungen → HTTPS-Zertifikat** wählst du

- das **Zertifikat** als PEM oder DER (`.pem`, `.crt`, `.cer`; Zwischenzertifikate dürfen in derselben Datei folgen) und den **privaten Schlüssel** (`.key`, `.pem`), oder
- eine **`.pfx`/`.p12`-Datei**, die beides enthält (so exportiert sie z. B. eine Windows-Zertifizierungsstelle).

Ist der Schlüssel bzw. die `.pfx`-Datei mit einem **Passwort** geschützt, trägst du es dazu ein; gespeichert wird es nicht. Spool Center prüft, ob Schlüssel und Zertifikat zusammengehören und ob das Zertifikat noch gilt, und nimmt es dann sofort in Gebrauch – ohne Neustart. Die Karte zeigt, für welche Namen es gilt, wer es ausgestellt hat, bis wann es gilt (rot ab 30 Tagen vor Ablauf) und den SHA-256-Fingerabdruck. **Zurück zu selbst signiert** entfernt das eigene Zertifikat wieder.

Das Zertifikat sollte alle Namen und Adressen enthalten, unter denen die Oberfläche aufgerufen wird (z. B. `druck.firma.local` und die IP-Adresse). Ein eigenes Zertifikat erneuert Spool Center nicht selbst – rechtzeitig ein neues hinterlegen.

**Auch fürs Drucken:** Ein eigenes Zertifikat gilt zugleich für verschlüsseltes Drucken (`ipps`, `https://`) auf dem Druckport 631 – ein zweites Zertifikat ist nicht nötig. Das Startskript gibt es CUPS innerhalb weniger Sekunden weiter, unter allen Namen, nach denen CUPS sucht (Rechnername, die Namen im Zertifikat, die Namen der eigenen Adressen); das Containerprotokoll meldet „Printing (ipps): own certificate used for …“. Ohne eigenes Zertifikat gilt fürs Drucken ein selbst signiertes, das bei Neustarts und Updates gleich bleibt. Verschlüsselt drucken die Clients nur, wenn das in der **Verteilung** eingeschaltet ist.

### Ein Zertifikat für beide Server (Redundanz)

Jeder Server hat sein eigenes Zertifikat; es wird **nicht übertragen**. Am einfachsten ist **ein** Zertifikat, das du auf beiden Servern hinterlegst:

1. **Namen im DNS:** Jeder Server hat seinen Namen, und die gemeinsame Adresse bekommt einen eigenen – im Beispiel `druck1.firma.local` → `192.168.0.247`, `druck2.firma.local` → `192.168.0.249` und `druck.firma.local` → `192.168.0.250`, die gemeinsame Adresse.
2. **Zertifikat ausstellen:** In deiner Zertifizierungsstelle ein Zertifikat mit allen drei Namen als **alternative Namen** (SAN, *Subject Alternative Name*) ausstellen, am besten auch mit den drei IP-Adressen. Ein Zertifikat darf beliebig viele Namen enthalten; der Browser prüft nur, ob der Name aus der Adresszeile darunter ist.
3. **Auf beiden Servern hinterlegen:** dasselbe Zertifikat samt Schlüssel unter **Einstellungen → HTTPS-Zertifikat** – am passiven Server genauso wie am aktiven, das wird nicht gespiegelt.
4. **Clients auf den Namen umstellen:** Unter **Einstellungen → Allgemein → Adresse des Servers für Clients** den gemeinsamen Namen (`druck.firma.local`) eintragen und die Skripte unter **Verteilung** neu erzeugen. Sonst stünde die IP der gemeinsamen Adresse darin – das geht auch, beim verschlüsselten Drucken muss die IP dann aber im Zertifikat stehen.

**Wohin man kommt, entscheidet die Adresse, nicht das Zertifikat:** `druck1` und `druck2` führen immer zu genau diesem Server, `druck.firma.local` zu dem, der gerade aktiv ist – nach einem Wechsel also automatisch zum anderen. Weil auf beiden dasselbe Zertifikat liegt, passt es in jedem Fall, und der Browser warnt nicht.

**Wechsel des Zertifikats im laufenden Betrieb:** Die Kopplung bleibt bestehen. Die beiden Server sprechen untereinander über HTTPS, prüfen dabei aber das Zertifikat des Partners nicht (reines HTTP, wenn der Partner mit `WEB_HTTPS=false` läuft); die Konfiguration schützt die Signatur mit dem Kopplungsschlüssel, nicht TLS. Du kannst also auf einem Server nach dem anderen von selbst signiert auf das eigene Zertifikat wechseln, ohne neu zu koppeln.

**Hinter einem Reverse Proxy**, der TLS selbst übernimmt: in der `.env` `WEB_HTTPS=false` und `TRUST_PROXY=true` setzen und Port 8631 in der Firewall nur für den Proxy öffnen.

Zertifikat und Schlüssel liegen in `data/app/tls` (nur für Spool Center lesbar).

## Active Directory

Die Anbindung an Active Directory ist freiwillig – ohne sie meldest du dich mit dem lokalen Admin an, und alles andere funktioniert genauso. Mit ihr

- melden sich die Mitglieder einer **Admin-Gruppe** mit ihrem Windows-Konto an (verschachtelte Gruppen eingeschlossen; der lokale Admin bleibt als Notzugang),
- lassen sich die **AD-Gruppen** eines Druckers aus dem Verzeichnis auswählen statt von Hand tippen – dafür braucht es ein **Dienstkonto**.

Eingerichtet wird alles unter **Einstellungen → Active Directory**:

- **Domänencontroller:** Namen (oder Adressen), mehrere durch Kommas getrennt; genommen wird der erste, der antwortet.
- **Verbindung** – immer verschlüsselt, Passwörter gehen nie im Klartext übers Netz: **LDAPS (Port 636)** bzw. **StartTLS (Port 389)** – die Domänencontroller brauchen dafür ein Zertifikat (siehe *Zertifikat der Domänencontroller* unten); die Prüfung lässt sich abschalten, ist dann aber nicht mehr gegen einen falschen Server geschützt. Oder **Kerberos (Port 389, ohne Zertifikat)** für Domänen, deren Domänencontroller kein Zertifikat haben: Die Verbindung wird wie unter Windows per Kerberos signiert und versiegelt (mindestens 56-Bit-Verschlüsselung, meist 256). Voraussetzungen: die **vollen Namen** der Domänencontroller (`dc1.firma.local`, keine IP-Adressen), die **Domäne**, Port 88 (Kerberos) und 389 erreichbar, und die Uhr des Servers darf höchstens 5 Minuten abweichen.
- **Domäne** und **Basis-DN** (leer: aus der Domäne gebildet, `DC=firma,DC=local`).
- **Dienstkonto** und **Passwort:** ein einfaches Domänenkonto ohne besondere Rechte, das nur liest, z. B. `svc-spoolcenter`. Das Passwort wird nie wieder angezeigt; leer lassen behält das gespeicherte.
- **Admin-Gruppe** (optional): Name oder DN. Leer: keine Anmeldung mit AD-Konten.

**Zertifikat der Domänencontroller** (LDAPS, StartTLS): Stammt es von eurer eigenen Zertifizierungsstelle, gibt es zwei Wege:

- **Vom Domänencontroller abrufen:** Spool Center verbindet sich mit den eingetragenen Domänencontrollern und zeigt, welchem Zertifikat es vertrauen würde – Ausgestellt für, Ausgestellt von, gültig bis und die Fingerabdrücke (SHA-256 und SHA-1; Windows zeigt SHA-1 als *Fingerabdruck*). Zeigen die Domänencontroller ihre Zertifizierungsstelle mit oder steht deren Adresse im Zertifikat, wird die **Zertifizierungsstelle** angeboten; das gilt dann auch nach einer Erneuerung. Sonst – etwa bei Samba – werden die **Zertifikate der Domänencontroller** selbst angeboten; nach einer Erneuerung einfach erneut abrufen. Spool Center prüft das Angebot vorher mit einer echten Testverbindung zu jedem Domänencontroller und warnt, wenn ein Domänencontroller nicht unter dem eingetragenen Namen im Zertifikat steht. Die Adressen im Formular müssen dafür noch nicht gespeichert sein.
- **Zertifikat eurer CA …:** das Zertifikat der Zertifizierungsstelle als Datei hinterlegen (PEM).

**Vor „Vertrauen“ den Fingerabdruck vergleichen**, etwa auf einem Domänencontroller in `certlm.msc` (Eigene Zertifikate bzw. Vertrauenswürdige Stammzertifizierungsstellen → Zertifikat → Details → Fingerabdruck): Im Netz könnte sich sonst jemand als Domänencontroller ausgeben.

**Verbindung testen** meldet sich mit dem Dienstkonto an und sucht die Domäne und die Admin-Gruppe.

**OUs mit Druckergruppen:** Mit **OUs auswählen …** hakst du im Baum der Domäne die OUs an, in denen eure Druckergruppen liegen – eine für alle, oder mehrere, z. B. wenn jeder Admin oder Mandant seine eigene OU hat. Gesucht wird in den gewählten OUs mit allem darunter; ist keine gewählt, in der ganzen Domäne. Beim Drucker unter **Bearbeiten …** gibt es dann statt des Textfelds ein Suchfeld mit Vorschlägen; eine Gruppe, die nicht gefunden wird, lässt sich mit Enter trotzdem übernehmen und wird markiert.

**Redundanz:** Die Einstellungen gehen mit auf den passiven Server; das Passwort des Dienstkontos ist dabei mit dem Kopplungsschlüssel verschlüsselt. In der Sicherungsdatei fehlt es.

**Alternativ in der `.env`** (wie vor Version 0.13): Ist dort `LDAP_URL` gesetzt, gilt die `.env`, und die Weboberfläche zeigt die Werte nur an.

```env
LDAP_URL=ldaps://dc1.firma.local
LDAP_DOMAIN=firma.local
LDAP_BASE_DN=DC=firma,DC=local
LDAP_ADMIN_GROUP=CN=Druck-Admins,OU=Gruppen,DC=firma,DC=local
LDAP_BIND_USER=svc-spoolcenter
LDAP_BIND_PASSWORD=…
```

Ohne Zertifikat: `LDAP_URL=ldap://dc1.firma.local` und `LDAP_KERBEROS=true`. Mit StartTLS: `LDAP_STARTTLS=true`. Eigene Zertifizierungsstelle: CA-Datei nach `data/` legen und `LDAP_CA_FILE=/data/firma-ca.pem` setzen. Unverschlüsseltes `ldap://` ohne StartTLS oder Kerberos lehnt Spool Center ab.

## Einrichtung aus einer Datei

Statt alles anzuklicken, kannst du Spool Center auch aus einer Datei einrichten – praktisch, wenn ein anderes System (Ansible, eine Serverlösung) den Druckserver aufsetzt. Du brauchst das nicht: Ohne die Einstellung `CONFIG_FILE` ändert sich nichts.

1. Die Vorlage [`spoolcenter.example.toml`](https://github.com/soleil0815/spoolcenter/blob/main/spoolcenter.example.toml) als `config/spoolcenter.toml` neben die `docker-compose.yml` legen und anpassen. JSON geht genauso (`.json`).
2. In der `docker-compose.yml` unter `volumes` die Zeile `- ./config:/config:ro` ergänzen und in der `.env` `CONFIG_FILE=/config/spoolcenter.toml` eintragen.
3. `docker compose up -d`. Unter **Einstellungen** erscheint oben die Karte **Konfigurationsdatei** – mit dem Zeitpunkt der letzten Übernahme und allen Fehlern.

**Was die Datei kann:** Einstellungen, lokaler Admin, HTTPS-Zertifikat, Active Directory, OpenID Connect, API-Token und Drucker. Ein Abschnitt, der fehlt, bleibt, wie er ist, und lässt sich weiter in der Oberfläche ändern. Was in der Datei steht, ist in der Oberfläche gesperrt. Anhalten, Fortsetzen und Testseite gehen immer.

**Drucker:** Neue legt Spool Center an, vorhandene mit gleichem Warteschlangennamen passt es an. Drucker, die nicht in der Datei stehen, bleiben – außer mit `remove_unlisted_printers = true`, dann werden sie gelöscht. Ist ein Drucker beim Anlegen ausgeschaltet, versucht es Spool Center jede Minute wieder.

**Nur die Adresse angeben:** Mit `address = "192.0.2.10"` statt `uri` und `driver` findet Spool Center den Rest selbst heraus, wie beim Klick auf **Abfragen**: treiberlos, wenn der Drucker es kann; sonst den Treiber für genau dieses Modell; sonst eine Beschreibung, die der Drucker per IPP selbst liefert. Drucker ohne IPP (Port 9100) werden per SNMP nach dem Modell gefragt. Gibt es keine sichere Antwort, rät Spool Center nicht, sondern zeigt den Fehler auf der Karte **Konfigurationsdatei**; dann `uri`, `driver` und bei Bedarf `ppd` eintragen. Gefragt wird nur bei einem neuen Drucker oder einer neuen Adresse – was läuft, bleibt, wie es ist.

**Passwörter** stehen nie in der Datei, sondern in eigenen Dateien, auf die sie zeigt (`password_file`, `client_secret_file` …), z. B. Docker- oder Podman-Secrets. Sie dürfen root gehören.

**Änderungen** an der Datei oder an einem Secret übernimmt Spool Center innerhalb weniger Sekunden ohne Neustart. Ist die Datei fehlerhaft, ändert sich gar nichts: Gedruckt wird mit dem letzten gültigen Stand weiter, der Fehler steht im Containerprotokoll und in den Einstellungen. Vorher prüfen: `docker exec spoolcenter spoolcenter-config-check /config/spoolcenter.toml`.

**Abschnitt entfernt:** Was er gesetzt hat, bleibt bestehen und wird wieder änderbar. Nur API-Token aus der Datei gelten dann nicht mehr. **Redundanz:** dieselbe Datei auf beiden Servern hinterlegen; Einstellungen, Active Directory und Drucker übernimmt nur der aktive.

## Anmeldung mit OpenID Connect

Gibt es bei euch eine zentrale Anmeldung (Authelia, Keycloak, Entra ID …), können sich Admins damit an Spool Center anmelden. Der lokale Admin bleibt als Notzugang.

1. **Einstellungen → Anmeldung und API** öffnen und die **Rückkehr-Adresse** kopieren.
2. Beim Anmeldedienst einen Client anlegen: Typ vertraulich mit Geheimnis (oder öffentlich mit PKCE), Ablauf „Authorization Code“, die Rückkehr-Adresse genau so eintragen, Scopes `openid profile email groups`.
3. In Spool Center Adresse, Client-ID, Geheimnis und **Admin-Gruppe** eintragen, **Prüfen und speichern**. Auf der Anmeldeseite steht danach eine zweite Schaltfläche.

- **Nur die Admin-Gruppe darf hinein.** Ohne sie lässt sich die Anmeldung nicht einschalten, sonst käme jeder hinein, den der Dienst kennt.
- **Rückkehr-Adresse:** Sie richtet sich nach der Adresse im Browser. Wer Spool Center unter mehreren Namen aufruft, trägt sie für jeden Namen ein.
- **Entra ID** liefert Gruppen als Objekt-ID; diese als Admin-Gruppe eintragen und im App-Token den Gruppen-Claim einschalten. Unter **Weitere Optionen** den Scope `groups` entfernen, den Entra ID nicht kennt.
- **Eigene Zertifizierungsstelle:** deren Zertifikat (PEM) auf der Karte hinterlegen. Die Verbindung zum Dienst wird immer geprüft.
- **Abmelden** beendet nur die Sitzung in Spool Center. Eine Sitzung endet spätestens nach 24 Stunden.
- **Redundanz:** Die Einstellung gilt je Server, also auf beiden eintragen (jeder Server hat seine eigene Rückkehr-Adresse, dazu kommt die gemeinsame).

Geprüft ist das mit einem nachgebauten Dienst in den automatischen Tests, nicht mit jedem der genannten Produkte.

## Zugang für Programme (API-Token)

Programme melden sich mit einem Token an statt mit Benutzername und Passwort: **Einstellungen → Anmeldung und API → Neues Token**. Es wird nur einmal angezeigt. **Lesen** darf alles ansehen, **Verwalten** auch ändern – ausgenommen Token und die Anmeldung mit OpenID Connect. Gib Programmen, die nur überwachen, das Recht Lesen.

```sh
curl --cacert ca.pem -H "Authorization: Bearer sc_…" https://druck.firma.local:8631/api/printers
```

| Aufruf | Zweck |
|---|---|
| `GET /api/printers` | Drucker mit Zustand und Füllständen |
| `POST /api/printers` | Drucker anlegen |
| `PUT /api/printers/NAME`, `DELETE /api/printers/NAME` | Drucker ändern, löschen |
| `GET /api/jobs`, `GET /api/jobs?which=completed` | wartende und erledigte Aufträge |
| `GET /api/settings`, `PUT /api/settings` | Einstellungen |
| `GET /api/diagnose` | Diagnose |

Gesendet und geantwortet wird JSON. Im Protokoll steht das Token mit seinem Namen (`token:NAME`). Bis Version 1.0 können sich die Aufrufe ändern; Änderungen stehen im Changelog. Token gelten je Server.

## Sicherung

Unter **Einstellungen → Sicherung und Diagnose** lädt **Sicherung herunterladen** Drucker (mit ihren AD-Gruppen), Standardwerte, Einstellungen, Active Directory, Datenschutzblatt, E-Mail-Einstellungen und Vorlagen als JSON-Datei herunter – ohne Passwörter.

**Sicherung einspielen …** legt fehlende Drucker und Vorlagen an; vorhandene bleiben unverändert. Treiberlose Drucker müssen dabei erreichbar sein, denn Spool Center fragt sie beim Anlegen ab. Active Directory wird übernommen, wenn hier noch keines eingerichtet ist; das Passwort des Dienstkontos trägst du neu ein. Das Ergebnis zeigt, was passiert ist.

**Als Konfigurationsdatei herunterladen** liefert dieselbe Einrichtung als `spoolcenter.toml`. Damit richtet sich ein leerer Server beim Start selbst ein (siehe *Einrichtung aus einer Datei*). Passwörter, Schlüssel und Zertifikate sind nicht drin; was fehlt, steht oben in der Datei. Vorlagen der Verteilung und das Datenschutzblatt gibt es nur in der JSON-Sicherung.

**Automatisch sichern:** Eingeschaltet schreibt Spool Center beides – `spoolcenter.json` und `spoolcenter.toml` – kurz nach jeder Änderung in den Ordner `data/backup` auf dem Server und behält zusätzlich die letzten 20 Stände mit Datum im Namen. Ob es klappt, steht gleich unter dem Schalter.

Damit die Sicherung einen Ausfall des Servers überlebt, gehört sie auf ein anderes Gerät. Dafür in der `docker-compose.yml` unter `volumes` eine eingehängte Platte oder Netzwerkfreigabe angeben, z. B. `- /mnt/nas/spoolcenter:/data/backup`, und `docker compose up -d` ausführen. Der Ordner muss für den Benutzer im Container beschreibbar sein.

**Neuer Server aus der Sicherung:** `spoolcenter.toml` in den Ordner `config` neben der `docker-compose.yml` legen, `CONFIG_FILE` eintragen, die fehlenden Passwörter ergänzen und starten. Oder leer starten und in der Oberfläche `spoolcenter.json` einspielen.

Für eine vollständige Sicherung (mit Admin-Konto und Protokoll) sicherst du den Ordner `./data` – am besten bei gestopptem Container.

## Druckerdaten und E-Mail

Unter **Einstellungen → Überwachung** legst du fest, wie Spool Center die Drucker per SNMP fragt und ob es E-Mails verschickt.

### Was die Übersicht zeigt

- **Zähler:** wie viele Seiten der Drucker insgesamt gedruckt hat und wie viele davon in den letzten 30 Tagen. Der Verlauf beginnt mit dem ersten Tag, an dem Spool Center den Zähler gelesen hat; bis dahin steht dort die kürzere Zeit.
- **Seriennummer**, auch über das Suchfeld zu finden.
- **Reicht für etwa … Seiten:** nur wenn der Drucker sein Material in Seiten zählt. Es ist seine eigene Schätzung. Viele Modelle melden nur Prozent, dann fehlt die Zeile.

Zustand und Füllstände kommen wie bisher per IPP. Seitenzähler, Seriennummer und Restseiten kommen meist per SNMP. Drucker ohne IPP (Port 9100) zeigen jetzt auch Füllstände, wenn sie auf SNMP antworten. Hängt ein Drucker per USB an einem Router, verrät der meist nichts.

### SNMP einrichten

In den meisten Netzen ist nichts zu tun: Eingetragen ist die übliche Community `public`.

1. **Andere Community:** Trag sie unter **Communitys** ein, eine pro Zeile, höchstens fünf. Spool Center probiert sie bei jedem Gerät durch.
2. **SNMP v3:** **Benutzer hinzufügen**, höchstens fünf. Name, Verfahren und Passwörter müssen genauso im Drucker stehen. Wähle SHA-256 und AES-128, wenn der Drucker es kann; MD5 und DES sind nur für alte Geräte da. Passwörter brauchen mindestens acht Zeichen.
3. **Speichern**, dann unter **Ausprobieren** die Adresse eines Druckers eintragen und auf **Testen** klicken.

**Ein Drucker mit eigenem Zugang:** Unter **Weitere Aktionen → Bearbeiten …** ganz unten im Feld **SNMP**. Dort lässt sich SNMP für einen einzelnen Drucker auch abschalten.

**SNMP ganz abschalten:** Leere die Liste der Communitys und entferne alle Benutzer.

Eine Community geht unverschlüsselt durchs Netz und ist kaum ein Schutz. Wichtig ist, am Drucker das **Schreiben** per SNMP abzuschalten (oft die Community `private`). Spool Center liest nur.

### E-Mails einrichten

Alles ist aus, bis du es einschaltest.

1. **Bericht über alle Drucker:** täglich, wöchentlich oder am Monatsersten, zur gewählten Uhrzeit (Zeitzone `TZ` in der `.env`).
2. **Sofort melden, wenn Material knapp wird:** eine E-Mail, sobald ein Füllstand die Grenze erreicht. Die nächste kommt erst, wenn das Material getauscht wurde und wieder knapp wird.
3. **Störungen sofort melden:** Papierstau, Papier leer, Klappe offen und Ähnliches. Gemeldet wird erst, was bei zwei Abfragen nacheinander da ist, also nach etwa fünf bis zehn Minuten. Ein ausgeschalteter Drucker ist keine Störung.
4. **Empfänger:** eine Person oder dein Ticketsystem. Sofortmeldungen kommen einzeln je Drucker, so wird jede ein eigenes Ticket.
5. **Mailserver** eintragen, dann **Speichern und Bericht jetzt senden**.

| Verschlüsselung | Üblicher Port |
|---|---|
| STARTTLS | 587 |
| TLS | 465 |
| Keine | 25, nur für interne Server ohne Anmeldung |

Ein Passwort schickt Spool Center nur über eine verschlüsselte Verbindung. Kommt eine E-Mail nicht durch, steht der Grund auf dieser Seite, und Spool Center versucht es nach 15 Minuten wieder.

Die E-Mails enthalten Druckername, Standort, Modell, Zustand, Füllstände, Zähler und Seriennummer. Über Druckaufträge und Benutzer steht nichts darin.

**Sicherung und Redundanz:** Die E-Mail-Einstellungen sind in der Sicherung (JSON), das Passwort nicht. SNMP-Zugänge fehlen dort ganz, weil sie selbst Passwörter sind. In der Konfigurationsdatei steht beides nicht. Bei Redundanz gehen alle Angaben verschlüsselt auf den zweiten Server, und nur der aktive Server verschickt E-Mails.

## Datenschutzblatt

Unter **Einstellungen → Datenschutz** gibt es ein Blatt für deine Leitung oder die datenschutzbeauftragte Person: einen Eintrag für das Verzeichnis von Verarbeitungstätigkeiten nach Art. 30 DSGVO. Was Spool Center selbst weiß, steht schon drin.

1. **Bitte ausfüllen:** Bei diesen Feldern fehlt noch etwas, das nur du weißt, z. B. Name und Anschrift der Einrichtung.
2. **Automatisch:** Diese Texte kommen aus den jetzigen Einstellungen, z. B. Löschfristen, Verschlüsselung und wer sich anmelden darf. Ändern sich die Einstellungen, ändert sich der Text mit. Passt etwas nicht, überschreib ihn einfach.
3. **Speichern und drucken** öffnet den Druckdialog des Browsers. Dort kannst du auch **Als PDF speichern** wählen. Leere Felder bekommen Linien zum Ausfüllen von Hand, unten ist Platz für Unterschriften.

**Später abgleichen:** Hat sich seit dem letzten Speichern etwas geändert, steht am Feld **seit dem Speichern geändert**. Hast du dort einen eigenen Text, siehst du darunter, was nach den jetzigen Einstellungen gilt. **Automatischen Text nehmen** verwirft deinen Text. Mit **Speichern** bestätigst du den jetzigen Stand.

Unter **Danach könnte jemand fragen** steht, was bei einer Prüfung auffallen kann, z. B. unverschlüsselte Verbindungen. Dieser Kasten wird nicht mitgedruckt.

Die **Rechtsgrundlage** ist nur ein Vorschlag. Das Blatt hilft beim Ausfüllen und ersetzt keine Rechtsberatung. Was Drucker selbst speichern und wie lange Docker oder Podman das Container-Protokoll aufhebt, kann Spool Center nicht wissen – das gehört unter **Weitere Maßnahmen vor Ort**.

Deine Angaben sind in der Sicherung (JSON) enthalten und gehen bei Redundanz mit auf den zweiten Server. In der Konfigurationsdatei und im Diagnosepaket stehen sie nicht.

## Diagnose

Unter **Einstellungen → Sicherung und Diagnose** prüft Spool Center sich selbst und zeigt, was nicht stimmt – als **Fehler**, **Warnung** oder **Hinweis**: Gesundheitscheck des Containers, CUPS und die übrigen Dienste, Drucker (Gerätekennung für Windows, angehalten, Fehlermeldungen des Druckers, allgemeiner PostScript-Treiber), wartende und fehlgeschlagene Aufträge, HTTPS-Zertifikat, Redundanz, freier Platz, Fehler im Protokoll und Vorlagen mit gelöschten Druckern.

**Diagnosepaket herunterladen** erzeugt eine ZIP-Datei zum Weitergeben, wenn du Hilfe brauchst:

- `summary.txt` – Befunde und das Wichtigste auf einen Blick, `diagnose.json` – alle Einzelheiten (Versionen, Dienste, Gesundheitscheck, Drucker, Aufträge, Zertifikat, Redundanz, Datenbank, Einstellungen, `.env`), `log.txt` – die neuesten Zeilen des Programmprotokolls und des Containerstarts.
- **Anonymisiert:** IP-Adressen, Rechner- und Domänennamen, E-Mail-Adressen, AD-Pfade und Benutzernamen werden durch Platzhalter wie `ip-2 (private)` oder `host-1` ersetzt – derselbe Wert bekommt im Paket immer denselben Platzhalter, Zusammenhänge bleiben also sichtbar. **Bewusst enthalten** sind Warteschlangen- und Anzeigenamen der Drucker, Modelle, Treiber und Drucker-UUIDs. **Nie enthalten** sind Passwörter, Schlüssel, Kopplungs- und Einrichtungscode, Dokumentnamen, Benutzernamen von Druckaufträgen, die Standorte der Drucker und ihre AD-Gruppen (nur deren Anzahl). Es wird nichts von selbst verschickt.

**Ohne Weboberfläche** (z. B. wenn Docker den Container als „ungesund“ meldet):

```sh
docker exec spoolcenter spoolcenter-diagnose                                  # Befunde als Text
docker exec spoolcenter spoolcenter-diagnose --zip > spoolcenter-diagnose.zip # das Paket
```

`--lang de` oder `--lang en` wählt die Sprache. Das Programmprotokoll liegt zusätzlich in `data/app/log/spoolcenter.log` (höchstens etwa 3 MB, ältere Teile werden verworfen).

## Redundanz (zwei Server)

Zwei Spool-Center-Server können sich eine **gemeinsame Adresse** teilen, auf die die Clients drucken. Sie gehört immer dem **aktiven** Server; der andere ist **passiv** und steht bereit. Fällt der aktive Server aus, übernimmt der andere die Adresse innerhalb weniger Sekunden, und es wird einfach weitergedruckt. Eingerichtet wird alles in der Weboberfläche: Ein Server wird **Master**, der zweite wird mit einem **Kopplungscode** als **Standby** an ihn gekoppelt.

![Zwei Server, eine gemeinsame Adresse](img/redundancy-de.svg)

- **Gemeinsame Adresse:** keepalived (VRRP) im Container trägt sie auf der Netzwerkkarte des aktiven Servers ein. Die beiden Server sprechen direkt miteinander, nicht mit dem ganzen Netz.
- **Konfiguration:** Drucker, Vorlagen und Einstellungen änderst du am aktiven Server. Der passive Server holt sie sich alle 30 Sekunden und spiegelt sie; seine Weboberfläche ist schreibgeschützt.
- **Bonjour/AirPrint:** Nur der aktive Server kündigt die Drucker an, auf beiden Servern unter demselben Namen. Macs und iPhones finden die Drucker nach einem Wechsel wieder.
- **Windows und Mac:** Die Skripte unter **Verteilung** zeigen automatisch auf die gemeinsame Adresse (oder auf den Namen unter *Adresse des Servers für Clients*, siehe *Ein Zertifikat für beide Server*).
- **Kein Zurückholen:** Kommt der ausgefallene Server wieder, bleibt er passiv. Ein zweiter Wechsel – und damit eine zweite kurze Unterbrechung – findet nicht statt.

**Lohnt sich das?** Für drei Drucker im Büro reicht meist ein Server: Fällt er aus, startet man ihn neu. Redundanz lohnt sich, wenn viele Leute aufs Drucken angewiesen sind, wenn der Server auf Hardware läuft, die ausfallen kann, oder wenn Updates und Wartung das Drucken nicht unterbrechen sollen.

### Voraussetzungen

- **Zwei Server** (oder VMs) mit Spool Center im **selben Netzsegment** (gleiches Subnetz, kein Router dazwischen).
- **Eine dritte, freie IPv4-Adresse** in diesem Subnetz als gemeinsame Adresse. Sie darf keinem Gerät gehören und muss **außerhalb des DHCP-Bereichs** liegen. Trag sie im Router oder in der IP-Adressverwaltung als reserviert ein. Spool Center prüft, ob die Adresse schon benutzt wird, und übernimmt sie dann nicht.
- **Das Recht `NET_ADMIN`** für den Container. Die `docker-compose.yml` aus dem Projekt enthält es (`cap_add: [NET_ADMIN]`). Nur das Startskript und keepalived behalten es; CUPS, Bonjour und die Weboberfläche laufen ohne. Fehlt es, zeigt die Redundanz-Karte einen Hinweis.
- **Firewalls zwischen den Servern** erlauben VRRP (IP-Protokoll 112) und TCP zum Webport (Standard 8631), in beide Richtungen.
- **Uhrzeit:** Die Uhren der beiden Server dürfen höchstens zwei Minuten auseinanderliegen (NTP).
- **Dieselbe Spool-Center-Version** auf beiden Servern.
- `BONJOUR=true` oder `BONJOUR=false`. Mit `BONJOUR=host` würde das avahi des Servers die Drucker auf beiden Servern ankündigen; das geht mit Redundanz nicht.

### Einrichten

Im Beispiel: Server 1 hat `192.168.0.247`, Server 2 hat `192.168.0.249`, die gemeinsame Adresse ist `192.168.0.250`.

1. **Server 1** wie gewohnt einrichten: Admin-Konto, Drucker, Vorlagen.
2. Auf Server 1 **Einstellungen → Redundanz → Diesen Server zum Master machen**: als **Gemeinsame Adresse** `192.168.0.250/24` eintragen (`/24` ist das Präfix des Netzes, 255.255.255.0), den **Bonjour-Namen** lassen oder ändern und **Zum Master machen** klicken.

   ![Diesen Server zum Master machen und mit einem Master koppeln](img/cluster-setup-de.jpg)

3. Spool Center zeigt den **Kopplungscode** (beginnt mit `SPC1-`). Mit **Kopieren** in die Zwischenablage übernehmen. Der Code ist nur jetzt sichtbar und gilt für genau eine Kopplung – geht er verloren, erzeugst du einfach einen neuen. Server 1 hält die gemeinsame Adresse jetzt allein und wartet auf den Standby.

   ![Der Kopplungscode – nur einmal sichtbar](img/cluster-code-de.jpg)

4. **Server 2** installieren und das Admin-Konto mit seinem eigenen Einrichtungscode anlegen. Drucker brauchst du dort nicht – er übernimmt alles vom Master.
5. Auf Server 2 **Einstellungen → Redundanz → Mit einem Master koppeln**: als **Adresse des Masters** die eigene Adresse von Server 1 eintragen (`192.168.0.247`, nicht die gemeinsame Adresse), den Code einfügen und **Koppeln** klicken. Die Rückfrage bestätigen: Drucker, Vorlagen und Einstellungen von Server 2 werden durch die des Masters ersetzt.
6. Nach wenigen Sekunden zeigen beide Server ihren Zustand links oben: Server 1 **Aktiv**, Server 2 **Passiv**. Beim Koppeln übernimmt keepalived die Adresse; dabei ist sie einmalig etwa fünf Sekunden nicht erreichbar.
7. **Clients:** Die Skripte für Windows und Mac unter **Verteilung** neu erzeugen – sie enthalten jetzt die gemeinsame Adresse – und in der Gruppenrichtlinie, in Intune bzw. in der MDM-Lösung austauschen. Macs und iPhones, die einen Drucker vorher über Bonjour hinzugefügt haben, fügen ihn einmal neu hinzu (er heißt jetzt „Drucker @ spoolcenter“).
8. **Weboberfläche:** ab jetzt über die gemeinsame Adresse öffnen (`https://192.168.0.250:8631`); sie führt immer zum aktiven Server.

![Einstellungen → Redundanz: Master mit gekoppeltem Standby](img/cluster-de.jpg)

**Die bisherige Adresse behalten:** Clients, die schon auf deinen bisherigen Server drucken, müssen nichts ändern, wenn dessen Adresse zur gemeinsamen Adresse wird. Gib Server 1 im Betriebssystem eine neue feste Adresse (z. B. `.247`) und trage beim Schritt „Zum Master machen“ die **alte Adresse** als gemeinsame Adresse ein. Danach Server 2 koppeln – Windows-Drucker, Macs und Skripte drucken weiter.

### Kopplung verwalten

Unter **Einstellungen → Redundanz** zeigt jeder Server seinen Zustand, den Partner, ob er erreichbar ist und wann die Konfiguration zuletzt übernommen wurde. Darunter stehen je nach Rolle diese Knöpfe:

| Knopf | Wo | Was passiert |
|---|---|---|
| Neuer Kopplungscode | Master | Der bisherige Code gilt nicht mehr. Ein gekoppelter Standby wird getrennt; danach koppelst du einen Server mit dem neuen Code – z. B. wenn der Standby ersetzt wird. |
| Redundanz beenden | Master | Beide Server arbeiten wieder allein, die gemeinsame Adresse wird aufgegeben. Clients, die auf sie drucken, erreichen keinen Server mehr, bis du sie umstellst oder die Redundanz neu einrichtest. |
| Kopplung lösen | Standby | Der Standby arbeitet wieder allein und behält seine Konfiguration. Der Master behält die gemeinsame Adresse und wartet auf einen neuen Standby. |
| Zum Master machen | Standby | Nur, wenn der alte Master endgültig weg ist: Der Standby wird Master, behält die gemeinsame Adresse und bekommt einen neuen Kopplungscode für einen neuen Standby. Ist der alte Master erreichbar, wird seine Redundanz beendet. |

Ist der Partner beim Lösen nicht erreichbar, sagt Spool Center Bescheid. Kommt er später wieder, merkt er, dass er nicht mehr gekoppelt ist, und übernimmt die gemeinsame Adresse nicht; sagt der Partner das 10 Minuten lang, beendet er seine Kopplung selbst (eine kürzere solche Antwort – die jeder fälschen könnte – ändert nichts).

### Was passiert, wenn …

| Situation | Was passiert |
|---|---|
| Der aktive Server fällt aus (Strom, Netz, Absturz) | Nach etwa 3 Sekunden übernimmt der Partner die gemeinsame Adresse und schaltet Bonjour ein. Windows druckt sofort weiter; Macs und iPhones brauchen nach einem harten Ausfall unter Umständen bis zu zwei Minuten (ihr Bonjour-Zwischenspeicher). |
| Der Container wird normal beendet (`docker compose down`, Update) | Der Server gibt die Adresse sofort ab (etwa eine Sekunde). |
| CUPS oder die Weboberfläche des aktiven Servers funktionieren nicht mehr | Die Gesundheitsprüfung merkt das innerhalb von etwa 10 Sekunden; der Server gibt die Adresse ab und der Partner übernimmt. |
| Der ausgefallene Server kommt zurück | Er bleibt passiv, übernimmt die Änderungen aus der Zwischenzeit und steht wieder als Reserve bereit. |
| Du willst die Adresse zurück auf den Master holen | Den Container auf dem aktiven Server neu starten (`docker compose restart`) – der Partner übernimmt. |
| Beide Server starten gleichzeitig | Der Master wird aktiv. |
| Die gemeinsame Adresse ist schon belegt | Der Server übernimmt sie nicht, zeigt **Adresskonflikt** und prüft alle zehn Sekunden neu. |

**Aufträge in der Warteschlange** eines ausfallenden Servers liegen auf dessen Platte und müssen neu gedruckt werden. Erledigte Aufträge und das Protokoll bleiben auf dem Server, der sie gedruckt hat.

### Was übertragen wird – und was nicht

| Wird zum passiven Server übertragen | Bleibt auf jedem Server getrennt |
|---|---|
| Drucker: Adresse, Treiber, Name, Standort, AD-Gruppen, Freigabe, Standardwerte (Fach, Papier, Duplex, Farbe), angehalten / nimmt keine Aufträge an | Admin-Konto und Passwort – am besten auf beiden Servern dasselbe Passwort |
| Einstellungen (Adresse für Clients, Dokumentnamen ausblenden, OUs mit Druckergruppen) und Active Directory aus der Weboberfläche (Passwort des Dienstkontos verschlüsselt) | Alle Werte der `.env`, auch ein dort eingetragenes Active Directory |
| Vorlagen für die Verteilungsskripte (Windows und Mac), Angaben im Datenschutzblatt, SNMP und E-Mail | Anmeldungen: Nach einem Wechsel meldest du dich neu an |
| | Druckaufträge, Protokoll, Füllstände und Seitenzähler (jeder Server fragt die Drucker selbst ab) |

Weicht die Konfiguration des passiven Servers einmal von der des aktiven ab (z. B. nach einem Absturz), merkt er das selbst und repariert sie.

**Am passiven Server** steht oben ein Hinweis mit einem Link zum aktiven Server. Knöpfe, die die Konfiguration ändern würden, sind abgeschaltet, und der Server lehnt solche Änderungen ab. Skripte erzeugen, Aufträge und Protokoll ansehen und Testseiten drucken geht wie gewohnt.

### Sicherheit der Redundanz

- **Kopplungscode:** Er enthält einen zufälligen Schlüssel (256 Bit). Wer ihn kennt, kann einen Server koppeln – behandle ihn wie ein Passwort, bis die Kopplung steht. Er wird nur einmal angezeigt und gilt für genau eine Kopplung: Beim Koppeln leiten beide Server daraus mit je einem Zufallswert einen neuen Schlüssel ab und nutzen nur noch diesen. Wer den Code später sieht, kann damit weder einen Server koppeln noch für den Partner sprechen (außer er hat auch den Datenverkehr der Kopplung selbst mitgeschnitten – also über HTTPS und nur in einem vertrauenswürdigen Netz koppeln). Verlässt der Standby die Kopplung, wartet der Master mit einem neuen Schlüssel – für den nächsten Standby einen neuen Code erzeugen. Ein neuer Code macht den alten ungültig.
- **Abgleich:** Jede Anfrage zwischen den Servern und jede Antwort ist mit HMAC-SHA256 und diesem Schlüssel signiert, einschließlich des Inhalts. Ein Server nimmt nur Anfragen an, die höchstens zwei Minuten alt sind, und jede nur einmal. Die Kopplungsanfrage wird von jeder Adresse im selben Netz angenommen, aber nur mit dem Schlüssel; danach antwortet ein Server nur noch der Adresse seines Partners. Keine Seite verwendet Daten, die nicht korrekt signiert sind.
- **Netz:** Die Konfiguration geht über HTTPS ohne Zertifikatsprüfung übers Netz, mit `WEB_HTTPS=false` unverschlüsselt (sie enthält keine Passwörter); vor Änderungen schützt sie die Signatur mit dem Kopplungsschlüssel. VRRP läuft nur zwischen den beiden Servern, keepalived ignoriert VRRP-Pakete anderer Adressen. Wie jede VRRP-Lösung setzt das ein vertrauenswürdiges lokales Netz voraus.
- **`NET_ADMIN`** erlaubt, Adressen der Netzwerkkarte des Servers zu ändern. Spool Center gibt dieses Recht nur dem Startskript und keepalived; wer Redundanz nie nutzt, kann die beiden `cap_add`-Zeilen aus der `docker-compose.yml` entfernen.
- Die Einstellungen der Redundanz liegen in `data/app/cluster.conf` (nur für Spool Center lesbar). Die Datei wird von der Weboberfläche geschrieben – bitte nicht von Hand ändern.

### Fehlersuche bei der Redundanz

Den Zustand zeigt **Einstellungen → Redundanz**, Einzelheiten stehen im Protokoll des Containers:

```sh
docker compose logs spoolcenter | grep -i -E "redundancy|keepalived|vrrp"
```

| Anzeige / Meldung | Ursache und Lösung |
|---|---|
| **Adresskonflikt** | Ein anderes Gerät benutzt die gemeinsame Adresse. Adresse freimachen – oder die Redundanz beenden und mit einer freien Adresse neu einrichten. |
| **Recht fehlt** | Dem Container fehlt `NET_ADMIN`: die `cap_add`-Zeilen in der `docker-compose.yml` ergänzen, dann `docker compose up -d`. |
| **Störung** | CUPS oder die Weboberfläche auf diesem Server sind nicht in Ordnung, oder `BONJOUR=host` ist gesetzt. Siehe Protokoll. |
| „Der Master nimmt diesen Code nicht an“ | Der Code ist alt oder unvollständig kopiert. Am Master einen neuen Code erzeugen. |
| „… ist kein Spool-Center-Master“ | Am anderen Server ist (noch) keine Redundanz eingerichtet, oder die Adresse stimmt nicht. |
| „… müssen im selben Netz liegen“ | Server und gemeinsame Adresse liegen in verschiedenen Subnetzen – das geht mit VRRP nicht. |
| Partner **nicht erreichbar** | Firewall sperrt den Webport, Partner aus, Adresse geändert. |
| „… Uhren … mehr als zwei Minuten“ | NTP auf beiden Servern einrichten. |
| Beide Server zeigen **Aktiv** | Sie hören die VRRP-Pakete des anderen nicht: IP-Protokoll 112 zwischen ihnen erlauben. |
| „Der Partner hat Version …“ | Beide Server auf dieselbe Version bringen (nacheinander aktualisieren). |

## Sicherheit

- CUPS wird ausschließlich über seinen lokalen Socket verwaltet. Die alte CUPS-Weboberfläche ist abgeschaltet, und CUPS lehnt Verwaltungsanfragen aus dem Netz ab.
- Admin-Passwörter werden mit scrypt gehasht. Sitzungen liegen auf dem Server, Cookies sind `HttpOnly` und `SameSite=Strict`; jede Änderung braucht ein CSRF-Token und kommt durch eine Herkunftsprüfung. Nach wiederholten Fehlanmeldungen bremst Spool Center weitere Versuche.
- Strenge Content Security Policy, keine externen Skripte oder Schriften.
- Die Weboberfläche läuft als eigener Benutzer ohne Root-Rechte.
- **HTTPS:** Die Weboberfläche spricht HTTPS (siehe *HTTPS-Zertifikat*); Anmeldung und Sitzung gehen nie unverschlüsselt übers Netz.
- Sicherheitsprobleme bitte wie in `SECURITY.md` im Projekt beschrieben melden.

## Fehlersuche

| Problem | Lösung |
|---|---|
| Der Container startet nicht, Port 631 belegt | CUPS des Servers vollständig entfernen (siehe Installation). |
| iPhone oder iPad fragt, ob das noch der zuvor benutzte Drucker ist | Das Zertifikat des Servers hat sich geändert. Das ist normal nach dem Hinterlegen oder Erneuern eines eigenen Zertifikats und einmalig nach dem Update von 0.17.0 oder älter: **Fortfahren** tippen. Bei Redundanz auf beiden Servern dasselbe Zertifikat hinterlegen. Kommt die Frage ohne solchen Anlass, erst prüfen, ob wirklich dein Server antwortet. |
| Macs und iPhones finden keine Drucker | Drucker freigegeben? Gleiches Subnetz? UDP 5353 offen? Läuft auf dem Server ein eigener avahi-daemon, `BONJOUR=host` setzen. |
| „Der Drucker liefert nicht alle Angaben für den treiberlosen Betrieb“ | AirPrint in der Weboberfläche des Druckers einschalten (manche Drucker liefern die Angaben nur damit) – oder „PostScript“ bzw. einen Treiber nach Modell wählen. |
| „Der Drucker antwortet weder per IPP noch per Rohdruck“ | Adresse prüfen, Drucker eingeschaltet? Firewall zwischen Server und Drucker (TCP 631, 9100)? |
| Windows meldet beim Einrichten „Der angegebene Drucker ist bereits vorhanden“, obwohl es den Drucker nicht gibt | Windows braucht Hersteller und Modell in der Gerätekennung des Druckers; dem allgemeinen PostScript-Treiber fehlen sie. Spool Center ergänzt sie selbst – bei bestehenden Druckern einmal beim ersten Start nach dem Update. Danach das Skript einfach noch einmal laufen lassen. |
| Agent meldet nach einer Umstellung „Der angegebene Drucker ist bereits vorhanden“, und der Drucker heißt „Name @ Server“ | Windows 11 hat den Drucker angelegt, aber unter eigenem Namen. Der Agent ab Version 4 gibt ihm beim nächsten Lauf den richtigen Namen: das aktuelle Paket unter **Verteilung** herunterladen und `spoolcenter-agent.ps1` in der Freigabe ersetzen. |
| Agent meldet einen Fehler mit `0x80070010`, der Drucker ist aber nirgends zu sehen | Windows hat von einem früher entfernten Drucker eine unsichtbare Kopplung behalten. Der Agent ab Version 6 räumt sie selbst weg: das aktuelle Paket unter **Verteilung** herunterladen, `spoolcenter-agent.ps1` in der Freigabe ersetzen und die Gruppenrichtlinie aktualisieren (`gpupdate /force`) oder den Rechner neu starten. |
| Unter Windows fehlen beidseitiger Druck oder Farbe, auf anderen Rechnern sind sie da | Windows hat Reste einer früheren Einrichtung verwendet und den Drucker nicht gefragt, was er kann. Den Drucker in den Einstellungen löschen und den Agenten starten (ab Version 6): Er prüft es nach dem Anlegen und richtet den Drucker bei Bedarf einmal von Grund auf neu ein. Steht danach ein Hinweis im Protokoll, den Rechner neu starten und das Ganze wiederholen. |
| Agent meldet „NOCH NICHT MOEGLICH“ | Der Rechner kann den Server unter der neuen Adresse nicht verwenden, der Grund steht in Klammern. Bei `https://` meist das Zertifikat: Vertraut der Rechner der Zertifizierungsstelle, und steht der Name aus der Richtlinie im Zertifikat? Der bisherige Drucker bleibt so lange erhalten. |
| Docker oder Dockhand melden den Container als „ungesund“, obwohl alles läuft | Container, die per Watchtower oder Dockhand mit ihren alten Einstellungen neu erstellt werden, behalten den Gesundheitscheck aus der Zeit vor HTTPS. Spool Center beantwortet ihn wieder; sauberer ist es, den Container einmal neu zu erstellen (`docker compose up -d --force-recreate`), dann gilt der aktuelle Check. |
| Windows-Skript richtet nichts ein | Als Computer-Startskript bzw. im Systemkontext ausführen. Protokoll unter `%ProgramData%\SpoolCenter\` ansehen. |
| Agent der Gruppenrichtlinie richtet nichts ein | Läuft er unter Computerkonfiguration als SYSTEM? Bei der sofortigen Aufgabe muss `NT-AUTORITÄT\SYSTEM` als Benutzerkonto stehen, nicht `%LogonUser%`. Laptop im Akkubetrieb: Bedingung „nur im Netzbetrieb“ ausschalten. Serveradresse in der Richtlinie prüfen. Dann `gpupdate /force` und den Agenten mit `-Check` starten. Protokoll: `%SystemRoot%\Logs\SpoolCenter\agent.log`. |
| Ein entfernter Drucker kommt nach dem Neustart als „Name @ Server“ wieder | Windows 11 legt zu jedem IPP-Drucker neben der Warteschlange ein Gerät an (Geräte-Manager → Softwaregeräte). Agent und Windows-Skript entfernen ab Agent-Version 3 bzw. Spool Center 0.15 beides. Drucker, die eine ältere Version entfernt hat, einmal von Hand in den Einstellungen löschen. |
| Ein Rechner bekommt mehr Drucker als gedacht | In **Spool-Center-Server** ist **Zuordnung aus Spool Center** angehakt: Dann kommen alle freigegebenen Drucker, die ohne AD-Gruppe auf jeden Rechner. Haken raus und die Liste **Drucker** pflegen – oder in Spool Center AD-Gruppen setzen. In der Liste steht ein Drucker mit leerer rechter Seite: Der geht an jeden Rechner der GPO. |
| Einrichtungscode verloren | Er steht im Protokoll des Containers (Zeile mit „setup code“) und in `data/app/setup-code.txt`. |
| Admin-Passwort vergessen | Sicherung herunterladen (falls noch eine Sitzung offen ist), Container stoppen, `data/app/spoolcenter.db` entfernen, Container starten und mit dem neuen Einrichtungscode ein Admin-Konto anlegen. Die Warteschlangen in CUPS bleiben erhalten; Einstellungen und Vorlagen kommen mit „Sicherung einspielen“ zurück. |

Das Protokoll des Containers zeigt Einzelheiten: `docker compose logs -f spoolcenter`. Was Spool Center selbst findet, zeigt **Einstellungen → Sicherung und Diagnose** – bei Problemen das Diagnosepaket mitschicken.

## Daten

Alles liegt im Ordner `./data` neben der `docker-compose.yml`:

| Ordner | Inhalt |
|---|---|
| `data/cups` | CUPS-Konfiguration, Warteschlangen, Druckerbeschreibungen |
| `data/spool` | wartende Aufträge und das Auftragsprotokoll |
| `data/backup` | automatische Sicherung der Konfiguration, wenn eingeschaltet |
| `data/app` | Admin-Konto, Sitzungen, Einstellungen, Vorlagen, Redundanz, Programmprotokoll (`log/`) |

Spool Center schreibt die CUPS-Konfigurationsdateien bei jedem Start neu; Einstellungen für den Start gehören in die `.env`, alles andere stellst du in der Weboberfläche ein.

**Lizenz:** Spool Center ist freie Software unter der GNU Affero General Public License, Version 3 oder später (AGPL-3.0-or-later). Version, Lizenz und ein Link zum Quellcode stehen unten in der Seitenleiste.
