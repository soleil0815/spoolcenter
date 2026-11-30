# Redundanz: zwei Server, eine Adresse

[English version](redundancy.md) · [Zurück zur README](../README.de.md)

Mit eingeschalteter Redundanz teilen sich zwei Spool-Center-Server eine **wandernde Adresse**. Die
Clients – Windows, Macs, iPhones – drucken immer nur an diese Adresse. Sie gehört dem **aktiven**
Server; der andere wartet im **Standby**. Fällt der aktive Server aus, übernimmt der Standby-Server
die Adresse innerhalb weniger Sekunden, und es wird einfach weitergedruckt.

```
                       Clients drucken an 192.168.0.250 (wandernde Adresse)
                                          │
              ┌───────────────────────────┴───────────────────────────┐
              ▼                                                       ▼
   ┌─────────────────────┐   VRRP (keepalived), jede Sekunde   ┌─────────────────────┐
   │  Server 1 – AKTIV   │ ◄─────────────────────────────────► │ Server 2 – STANDBY  │
   │  192.168.0.247      │                                     │  192.168.0.249      │
   │  + 192.168.0.250    │  Konfiguration, signiert, alle 30 s │                     │
   │  Bonjour an         │ ──────────────────────────────────► │  Bonjour aus        │
   └─────────────────────┘                                     └─────────────────────┘
```

- **Wandernde Adresse:** keepalived (VRRP) läuft im Container. Die beiden Server sprechen direkt
  miteinander (Unicast), nicht mit dem ganzen Netz.
- **Konfiguration:** Drucker, Vorlagen und Einstellungen änderst du nur am aktiven Server. Der
  Standby-Server holt sich die Konfiguration alle 30 Sekunden und spiegelt sie. Auf dem Standby-Server
  ist die Weboberfläche schreibgeschützt.
- **Bonjour/AirPrint:** Nur der aktive Server kündigt die Drucker an, auf beiden Servern unter
  demselben Namen. Macs und iPhones finden die Drucker nach einem Wechsel wieder.
- **Windows:** Die Skripte unter *Verteilung* zeigen automatisch auf die wandernde Adresse.
- **Kein Zurückholen:** Kommt der ausgefallene Server wieder, bleibt er im Standby. Ein zweiter
  Wechsel – und damit eine zweite kurze Unterbrechung – findet nicht statt.

## Lohnt sich das?

Für drei Drucker im Büro reicht meist ein Server: Fällt er aus, startet man ihn wieder. Redundanz
lohnt sich, wenn viele Leute aufs Drucken angewiesen sind, wenn der Server auf Hardware läuft, die
ausfallen kann, oder wenn Updates und Wartung das Drucken nicht unterbrechen sollen.

## Voraussetzungen

- **Zwei Linux-Server** (oder VMs) mit Docker im **selben Netzsegment** (gleiches Subnetz, kein Router
  dazwischen) – VRRP und die wandernde Adresse funktionieren nur innerhalb eines Segments.
- **Eine dritte, freie IPv4-Adresse** im selben Subnetz, die wandernde Adresse. Sie darf keinem Gerät
  gehören und muss **außerhalb des DHCP-Bereichs** liegen. Trag sie im Router oder in der
  IP-Adressverwaltung als reserviert ein, damit sie später niemand vergibt – sonst gibt es einen
  Adresskonflikt. Spool Center prüft beim Start, ob die Adresse schon benutzt wird, und bleibt dann
  passiv.
- **Das Recht `NET_ADMIN`** für den Container (er trägt die Adresse auf der Netzwerkkarte des Servers
  ein).
- **Firewalls zwischen den beiden Servern** erlauben: VRRP (IP-Protokoll 112) und TCP zum Webport
  (Standard 8631) – in beide Richtungen.
- **Uhrzeit:** Die Uhren der beiden Server dürfen höchstens zwei Minuten auseinanderliegen (NTP).
- **Dieselbe Spool-Center-Version** auf beiden Servern (nacheinander aktualisieren).
- `BONJOUR=true` (eigenes avahi im Container) oder `BONJOUR=false`. `BONJOUR=host` geht mit Redundanz
  nicht, weil sonst das avahi des Servers die Drucker auf beiden Servern ankündigen würde.

## Einrichten

Im Beispiel: Server 1 `192.168.0.247`, Server 2 `192.168.0.249`, wandernde Adresse `192.168.0.250`.

1. **Gemeinsamen Schlüssel erzeugen** (mindestens 32 Zeichen), z. B. auf einem der Server:

   ```sh
   openssl rand -hex 32
   ```

   Derselbe Schlüssel kommt in die `.env` **beider** Server. Behandle ihn wie ein Passwort.

2. **`.env` auf Server 1:**

   ```env
   CLUSTER_PEER=192.168.0.249
   CLUSTER_KEY=<der Schlüssel aus Schritt 1>
   CLUSTER_VIP=192.168.0.250/24
   CLUSTER_ROLE=primary
   ```

   **`.env` auf Server 2:**

   ```env
   CLUSTER_PEER=192.168.0.247
   CLUSTER_KEY=<derselbe Schlüssel>
   CLUSTER_VIP=192.168.0.250/24
   CLUSTER_ROLE=secondary
   ```

   `/24` ist das Präfix deines Netzes (255.255.255.0). Bei `CLUSTER_PEER` besser die Adresse statt
   eines Hostnamens nehmen – dann finden sich die Server auch, wenn DNS ausfällt.

3. **`docker-compose.yml` auf beiden Servern:** das `#` vor den beiden `cap_add`-Zeilen entfernen:

   ```yaml
       cap_add:
         - NET_ADMIN
   ```

4. **Server 1 starten** (`docker compose up -d`) und wie gewohnt einrichten: Einrichtungscode,
   Admin-Konto, Drucker. Nach ein paar Sekunden steht links oben **Aktiv**.

5. **Server 2 starten** und dessen Admin-Konto mit seinem eigenen Einrichtungscode anlegen
   (`docker compose logs spoolcenter | grep "setup code"`). Nimm dasselbe Passwort wie auf Server 1 –
   Admin-Konten werden nicht übertragen. Innerhalb einer halben Minute zeigt Server 2 **Standby** und
   hat alle Drucker, Vorlagen und Einstellungen von Server 1.

6. **Prüfen:** *Einstellungen → Redundanz* zeigt beide Server, ob der Partner erreichbar ist und wann
   die Konfiguration zuletzt übernommen wurde.

7. **Clients:** Die Windows-Skripte unter *Verteilung* neu erzeugen – sie enthalten jetzt die
   wandernde Adresse – und in der Gruppenrichtlinie bzw. in Intune austauschen. Macs und iPhones, die
   einen Drucker vor dem Einschalten über Bonjour hinzugefügt haben, sollten ihn einmal neu
   hinzufügen (er heißt jetzt `<Drucker> @ spoolcenter`).

8. **Weboberfläche:** ab jetzt über die wandernde Adresse öffnen (`http://192.168.0.250:8631`). Sie
   führt immer zum aktiven Server.

### Die bisherige Adresse behalten

Clients, die schon an deinen bisherigen Server drucken, müssen nichts ändern, wenn die bisherige
Adresse zur wandernden Adresse wird:

1. Server 1 bekommt eine neue feste Adresse (z. B. `.247`), Server 2 wird eingerichtet (z. B. `.249`).
2. Als `CLUSTER_VIP` auf beiden Servern die **alte Adresse** des Druckservers eintragen.
3. Erst Server 1, dann Server 2 starten – fertig. Windows-Drucker, Macs und Skripte drucken weiter.

## Was passiert, wenn …

| Situation | Was passiert |
|---|---|
| Der aktive Server fällt aus (Strom, Netz, Absturz) | Nach etwa 3 Sekunden übernimmt der Standby-Server die wandernde Adresse und schaltet Bonjour ein. Windows druckt sofort weiter; Macs und iPhones brauchen nach einem harten Ausfall unter Umständen bis zu zwei Minuten (ihr Bonjour-Zwischenspeicher). |
| Der Container wird normal beendet (`docker compose down`, Update) | Der Server gibt die Adresse sofort ab (etwa eine Sekunde). |
| CUPS oder die Weboberfläche auf dem aktiven Server funktionieren nicht mehr | Die Gesundheitsprüfung merkt das innerhalb von etwa 10 Sekunden; der Server gibt die Adresse ab und der Partner übernimmt. |
| Der ausgefallene Server kommt zurück | Er bleibt im Standby, übernimmt die Änderungen aus der Zwischenzeit und steht wieder als Reserve bereit. |
| Du willst die Adresse zurückholen | Den Container auf dem aktiven Server neu starten (`docker compose restart`) – der Partner übernimmt. |
| Beide Server starten gleichzeitig | Der `primary`-Server wird aktiv. |
| Ein frisch installierter Server wird zuerst aktiv | Er übernimmt die Konfiguration vom Partner; ein leerer Server überschreibt nie einen eingerichteten. |

**Aufträge, die in der Warteschlange** eines ausfallenden Servers warten, liegen auf dessen Platte und
gehen verloren; sie müssen neu gedruckt werden. Erledigte Aufträge und das Protokoll bleiben auf dem
Server, der sie gedruckt hat.

## Was übertragen wird – und was nicht

| Wird zum Standby-Server übertragen | Wird nicht übertragen (auf jedem Server getrennt) |
|---|---|
| Drucker: Adresse, Treiber, Name, Standort, Freigabe, Standardwerte (Fach, Papier, Duplex, Farbe), angehalten / nimmt keine Aufträge an | Admin-Konto und sein Passwort – auf jedem Server einrichten, am besten mit demselben Passwort |
| Einstellungen (Adresse für Clients, Dokumentnamen ausblenden) | Active-Directory-Einstellungen – sie stehen in der `.env` jedes Servers |
| Vorlagen für die Windows-Skripte | Anmeldungen: nach einem Wechsel meldest du dich neu an |
| | Druckaufträge und Protokoll, Füllstände (jeder Server fragt die Drucker selbst ab) |

Weicht die Konfiguration des Standby-Servers einmal von der des aktiven ab (z. B. nach einem
Absturz), merkt er das selbst und repariert sie.

## Arbeiten am Standby-Server

Der Standby-Server zeigt links oben **Standby** und einen Hinweis mit einem Link zum aktiven Server.
Knöpfe, die die Konfiguration ändern würden, sind abgeschaltet, und der Server lehnt solche
Änderungen ab. Windows-Skripte erzeugen, Aufträge und Protokoll ansehen und Drucker testen geht wie
gewohnt.

## Sicherheit

- **Abgleich:** Jede Anfrage zwischen den Servern und jede Antwort ist mit HMAC-SHA256 und
  `CLUSTER_KEY` signiert. Ein Server antwortet nur der Adresse seines Partners, nur auf Anfragen, die
  höchstens zwei Minuten alt sind, und auf jede Anfrage nur einmal. Keine Seite verwendet Daten, die
  nicht korrekt signiert sind.
- Die Konfiguration geht **unverschlüsselt** übers Netz (sie enthält keine Passwörter). Betreibe beide
  Server in einem Netz, dem du vertraust.
- **VRRP** läuft nur zwischen den beiden Servern (Unicast), und keepalived ignoriert VRRP-Pakete von
  anderen Adressen. Wie jede VRRP-Lösung setzt das ein vertrauenswürdiges lokales Netz voraus.
- **`NET_ADMIN`** erlaubt dem Container, Adressen der Netzwerkkarte des Servers zu ändern. Es wird
  nur für die Redundanz gebraucht – und sollte nur dann vergeben werden.

## Fehlersuche

Den Zustand zeigt *Einstellungen → Redundanz*, Einzelheiten stehen im Protokoll:

```sh
docker compose logs spoolcenter | grep -i -E "redundancy|keepalived|vrrp"
```

| Anzeige / Meldung | Ursache und Lösung |
|---|---|
| **Adresskonflikt** | Ein anderes Gerät benutzt die wandernde Adresse schon. Eine freie Adresse wählen, dann `docker compose up -d` (Neustart). |
| **Störung** | CUPS oder die Weboberfläche auf diesem Server sind nicht in Ordnung. Siehe Protokoll. |
| Der Container startet immer wieder neu | Eine Redundanz-Einstellung stimmt nicht oder `NET_ADMIN` fehlt – die letzten Zeilen im Protokoll nennen den Grund. |
| Partner **nicht erreichbar** | Firewall sperrt den Webport, falsches `CLUSTER_PEER`, Partner aus. |
| „wrong signature (CLUSTER_KEY differs?)“ | Die Schlüssel in den beiden `.env`-Dateien sind nicht gleich. |
| „time stamp too old or clocks differ …“ | Die Uhren liegen mehr als zwei Minuten auseinander – NTP einrichten. |
| Beide Server zeigen **Aktiv** | Sie hören die VRRP-Pakete des anderen nicht: IP-Protokoll 112 zwischen ihnen erlauben. |
| „Der Partner hat Version …“ | Beide Server auf dieselbe Version bringen. |

## Alle Einstellungen

| Variable | Standard | Bedeutung |
|---|---|---|
| `CLUSTER_PEER` | – | Adresse des Partner-Servers (mit `:Port`, falls sein Webport abweicht) |
| `CLUSTER_KEY` | – | Gemeinsamer Schlüssel, mindestens 32 Zeichen, auf beiden Servern gleich |
| `CLUSTER_VIP` | – | Wandernde Adresse mit Präfix, z. B. `192.168.0.250/24` |
| `CLUSTER_ROLE` | `primary` | `primary` auf einem Server, `secondary` auf dem anderen (entscheidet, wer aktiv wird, wenn beide starten) |
| `CLUSTER_NAME` | `spoolcenter` | Bonjour-Name des Paars (Drucker erscheinen als `<Drucker> @ spoolcenter`) |
| `CLUSTER_INTERFACE` | automatisch | Netzwerkkarte für die wandernde Adresse, nur falls die automatische Wahl nicht passt (z. B. `eth0`) |
| `CLUSTER_ROUTER_ID` | `51` | VRRP-Gruppennummer 1–255, nur ändern, wenn eine andere VRRP-Gruppe im Netz 51 benutzt |
| `CLUSTER_SYNC_INTERVAL` | `30` | Sekunden zwischen zwei Abgleichen (5–3600) |

Die Redundanz ist aus, solange `CLUSTER_PEER`, `CLUSTER_KEY` und `CLUSTER_VIP` leer sind.
