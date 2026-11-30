# Redundancy: two servers, one address

[Deutsche Version](redundancy.de.md) · [Back to the README](../README.md)

With redundancy switched on, two Spool Center servers share a **floating address**. Clients –
Windows, Macs, iPhones – only ever print to this address. It belongs to the **active** server; the
other one waits on **standby**. If the active server fails, the standby server takes over the address
within a few seconds and printing simply continues.

```
                       clients print to 192.168.0.250 (floating address)
                                          │
              ┌───────────────────────────┴───────────────────────────┐
              ▼                                                       ▼
   ┌─────────────────────┐   VRRP (keepalived), every second   ┌─────────────────────┐
   │  Server 1 – ACTIVE  │ ◄─────────────────────────────────► │ Server 2 – STANDBY  │
   │  192.168.0.247      │                                     │  192.168.0.249      │
   │  + 192.168.0.250    │   configuration, signed, every 30 s │                     │
   │  Bonjour on         │ ──────────────────────────────────► │  Bonjour off        │
   └─────────────────────┘                                     └─────────────────────┘
```

- **Floating address:** keepalived (VRRP) runs inside the container. The two servers talk to each
  other directly (unicast), not to the whole network.
- **Configuration:** you change printers, templates and settings only on the active server. The
  standby server fetches the configuration every 30 seconds and mirrors it. On the standby server the
  web interface is read-only.
- **Bonjour/AirPrint:** only the active server announces the printers, on both servers under the same
  name. Macs and iPhones find the printers again after a switch.
- **Windows:** the scripts under *Deployment* automatically point to the floating address.
- **No taking back:** when the failed server returns, it stays on standby. A second switch – and a
  second short interruption – does not happen.

## Is it worth it?

For three printers in an office, one server is usually enough: if it fails, you start it again.
Redundancy pays off when many people depend on printing, when the server runs on hardware that may
fail, or when updates and maintenance should not interrupt printing.

## Requirements

- **Two Linux servers** (or VMs) with Docker in the **same network segment** (same subnet, no router
  in between) – VRRP and the moving address only work within one segment.
- **A third, free IPv4 address** in the same subnet, the floating address. It must not belong to any
  device and must be **outside the DHCP range**. Reserve it in your router or IP address management so
  nobody hands it out later – otherwise there will be an address conflict. Spool Center checks at
  start whether the address is already in use and then stays passive.
- **The capability `NET_ADMIN`** for the container (it adds the address to the server's network card).
- **Firewalls between the two servers** allow: VRRP (IP protocol 112) and TCP to the web port
  (8631 by default) – in both directions.
- **Time:** the clocks of both servers may differ by at most two minutes (NTP).
- **Same Spool Center version** on both servers (update them one after the other).
- `BONJOUR=true` (own avahi in the container) or `BONJOUR=false`. `BONJOUR=host` cannot be combined
  with redundancy, because the server's avahi would announce the printers on both servers.

## Setting it up

The example uses server 1 `192.168.0.247`, server 2 `192.168.0.249` and the floating address
`192.168.0.250`.

1. **Create a shared key** (at least 32 characters), e.g. on one of the servers:

   ```sh
   openssl rand -hex 32
   ```

   The same key goes into the `.env` of **both** servers. Treat it like a password.

2. **`.env` on server 1:**

   ```env
   CLUSTER_PEER=192.168.0.249
   CLUSTER_KEY=<the key from step 1>
   CLUSTER_VIP=192.168.0.250/24
   CLUSTER_ROLE=primary
   ```

   **`.env` on server 2:**

   ```env
   CLUSTER_PEER=192.168.0.247
   CLUSTER_KEY=<the same key>
   CLUSTER_VIP=192.168.0.250/24
   CLUSTER_ROLE=secondary
   ```

   `/24` is the prefix of your network (255.255.255.0). Use the addresses, not host names, for
   `CLUSTER_PEER` – then the servers find each other even when DNS is down.

3. **`docker-compose.yml` on both servers:** remove the `#` in front of the two `cap_add` lines:

   ```yaml
       cap_add:
         - NET_ADMIN
   ```

4. **Start server 1** (`docker compose up -d`) and set it up as usual: setup code, admin account,
   printers. After a few seconds it shows **Active** at the top left.

5. **Start server 2** and set up its admin account with its own setup code
   (`docker compose logs spoolcenter | grep "setup code"`). Use the same password as on server 1 –
   admin accounts are not copied. Within half a minute server 2 shows **Standby** and has all
   printers, templates and settings of server 1.

6. **Check:** *Settings → Redundancy* shows both servers, whether the partner is reachable and when
   the configuration was last taken over.

7. **Clients:** create the Windows scripts again under *Deployment* – they now contain the floating
   address – and replace them in your group policy or Intune. Macs and iPhones that added a printer
   via Bonjour before the switch-on should add it once more (it now appears as
   `<printer> @ spoolcenter`).

8. **Web interface:** from now on open it through the floating address
   (`http://192.168.0.250:8631`). It always leads to the active server.

### Keeping the address you already use

Clients that already print to your existing server do not need to change anything if the existing
address becomes the floating address:

1. Give server 1 a new fixed address (e.g. `.247`) and set up server 2 (e.g. `.249`).
2. Use the **old address** of the print server as `CLUSTER_VIP` on both servers.
3. Start server 1, then server 2 – done. Windows printers, Macs and scripts keep working.

## What happens when …

| Situation | What happens |
|---|---|
| The active server fails (power, network, crash) | After about 3 seconds the standby server takes over the floating address and switches on Bonjour. Windows prints on immediately; Macs and iPhones may need up to two minutes after a hard failure (their Bonjour cache). |
| The container stops normally (`docker compose down`, update) | The server hands the address over at once (about one second). |
| CUPS or the web interface on the active server stops working | The health check notices it within about 10 seconds; the server gives up the address and the partner takes over. |
| The failed server returns | It stays on standby, takes over the changes made in the meantime and is ready again as a reserve. |
| You want to move the address back | Restart the container on the active server (`docker compose restart`) – the partner takes over. |
| Both servers start at the same time | The `primary` server becomes active. |
| A freshly installed server becomes active first | It takes the configuration from the partner; an empty server never overwrites a configured one. |

**Jobs waiting in the queue** of a server that fails are on that server's disk and are lost; print
them again. Completed jobs and the print log stay on the server that printed them.

## What is copied – and what not

| Copied to the standby server | Not copied (separate on each server) |
|---|---|
| Printers: address, driver, name, location, sharing, defaults (tray, paper, duplex, colour), paused / rejecting jobs | Admin account and its password – set up on each server, preferably with the same password |
| Settings (address for clients, hiding document names) | Active Directory settings – they are in each server's `.env` |
| Templates for the Windows scripts | Sign-ins: after a switch you sign in again |
| | Print jobs and print log, supply levels (each server queries the printers itself) |

If the standby server's configuration ever differs from the active one (e.g. after a crash), it
notices that on its own and repairs it.

## Working on the standby server

The standby server shows a **Standby** badge and a note with a link to the active server. Buttons that
would change the configuration are switched off, and the server refuses such changes. Generating
Windows scripts, viewing jobs and the log and testing printers work as usual.

## Security

- **Synchronisation:** every request between the servers and every answer is signed with
  HMAC-SHA256 using `CLUSTER_KEY`. A server only answers its partner's address, only requests that are
  at most two minutes old and each request only once. Neither side acts on data that is not
  correctly signed.
- The configuration travels **unencrypted** over the network (it contains no passwords). Run both
  servers in a network you trust.
- **VRRP** only runs between the two servers (unicast), and keepalived ignores VRRP packets from other
  addresses. Like every VRRP setup it relies on a trustworthy local network.
- **`NET_ADMIN`** allows the container to change addresses of the server's network card. It is only
  needed – and should only be given – with redundancy.

## Troubleshooting

The status is under *Settings → Redundancy*; details are in the log:

```sh
docker compose logs spoolcenter | grep -i -E "redundancy|keepalived|vrrp"
```

| Display / message | Cause and solution |
|---|---|
| **Address conflict** | Another device already uses the floating address. Choose a free address, then `docker compose up -d` (restart). |
| **Fault** | CUPS or the web interface on this server is not healthy. See the log. |
| The container restarts again and again | A redundancy setting is wrong or `NET_ADMIN` is missing – the last lines of the log name the reason. |
| Partner **not reachable** | Firewall blocks the web port, wrong `CLUSTER_PEER`, partner off. |
| "wrong signature (CLUSTER_KEY differs?)" | The keys in the two `.env` files are not identical. |
| "time stamp too old or clocks differ …" | The clocks differ by more than two minutes – set up NTP. |
| Both servers show **Active** | They do not hear each other's VRRP packets: allow IP protocol 112 between them. |
| "The partner runs version …" | Update both servers to the same version. |

## All settings

| Variable | Default | Meaning |
|---|---|---|
| `CLUSTER_PEER` | – | Address of the partner server (optionally `:port` if its web port differs) |
| `CLUSTER_KEY` | – | Shared key, at least 32 characters, identical on both servers |
| `CLUSTER_VIP` | – | Floating address with prefix, e.g. `192.168.0.250/24` |
| `CLUSTER_ROLE` | `primary` | `primary` on one server, `secondary` on the other (decides who becomes active when both start) |
| `CLUSTER_NAME` | `spoolcenter` | Bonjour name of the pair (printers appear as `<printer> @ spoolcenter`) |
| `CLUSTER_INTERFACE` | automatic | Network card for the floating address, only if the automatic choice is wrong (e.g. `eth0`) |
| `CLUSTER_ROUTER_ID` | `51` | VRRP group number 1–255, only change it if another VRRP group in the network uses 51 |
| `CLUSTER_SYNC_INTERVAL` | `30` | Seconds between two comparisons (5–3600) |

Redundancy is off as long as `CLUSTER_PEER`, `CLUSTER_KEY` and `CLUSTER_VIP` are empty.
