# Docker-Compose-LocalServer

The Docker Compose files behind my self-hosted home server, shared so others can reuse them. Each app lives in its own folder under [`docker/`](docker/), which mirrors `/opt/docker/` on the server.

Setting up a fresh machine? Follow **[Tutorial for new server.md](Tutorial%20for%20new%20server.md)**. It installs everything in the right order without port conflicts.

## How it fits together

```
            LAN / Tailscale clients
                     │  DNS: *.yourdomain.dedyn.io → server IP   (AdGuard Home rewrite)
                     ▼
     ┌──────── Nginx Proxy Manager (80 / 443, admin 81) ────────┐
     │   one wildcard Let's Encrypt cert via deSEC DNS-01       │
     │   proxies to  <container_name>:<internal port>           │
     └───────────────────────┬──────────────────────────────────┘
                             │  external docker network: proxy-net
     immich · navidrome · sure · floppy · uptime-kuma · dockhand · …
```

- **No published ports for web apps.** Every app with a web UI has its `ports:` section commented out and joins the external `proxy-net` network. Nginx Proxy Manager (NPM) reaches it as `http://<container_name>:<internal port>`, then adds your domain and SSL on top.
- **A single wildcard certificate.** NPM requests `*.yourdomain.dedyn.io` from Let's Encrypt using a deSEC DNS challenge. AdGuard Home reuses that same certificate for DNS-over-TLS and its HTTPS UI. A small `cert-sync` sidecar copies it from NPM's `letsencrypt/` folder into `adguardhome/certs/` every hour, and `cert-reload.sh` (daily cron) restarts AdGuard when the cert it serves differs from the synced one.
- **Host-network apps.** AdGuard Home, Home Assistant and the OpenThread border router use `network_mode: host` because they need raw DNS, mDNS or IPv6 access. NPM reaches them by the server's LAN IP rather than a container name.
- **Tailscale clients keep their real IP in NPM.** Tailscale masquerades everything it forwards, and since its 28 Oct 2026 update its rules run before Docker's, so NPM saw every Tailscale client (the Oracle VM too) as the `proxy-net` gateway and the VM's per-IP limit in `http_top.conf` stopped matching. [`scripts/tailscale-docker-realip.service`](docker/scripts/tailscale-docker-realip.service) (in `/etc/systemd/system`, enabled) clears Tailscale's mark on packets going into Docker bridges at every boot, so those skip the masquerade whatever the rule order; exit-node and LAN-route traffic keep it.
- **Hardened containers.** Where an image allows it, services run with `no-new-privileges` and `cap_drop: ALL`, adding back only the capabilities they need (each block is commented in its compose). Uptime Kuma has no Docker socket mount.
- **Scheduled jobs.** Three host cron entries run before the nightly Backrest backup (03:15): `adguardhome/cert-reload.sh` at 02:30, `sure/backup-db.sh` (a `pg_dump` of Sure, 7 days kept) at 02:50 and `wardrowbe/backup-db.sh` (the same for Wardrowbe; its Uptime Kuma push URL is passed in the cron line) at 02:55. See the tutorial, step 6.
- **Root SSD on btrfs with zstd compression** (since 17 Nov 2026, converted from ext4). The SSD has one subvolume per area: `@` (/), `@home`, `@opt-docker`, `@containerd`, `@docker`, `@log` and `@swap`, all mounted with `compress=zstd:1,noatime`.
  - **Snapshots:** each area can be snapshotted and restored on its own, so one broken app can be rolled back without touching the rest. The image stores (`@containerd`, `@docker`) are left out of snapshots, because images can be pulled again.
  - **Space:** the data went from 60 GB to 40 GB.
  - **Swap:** an 8 GB swapfile in `@swap` (`/swap/swapfile`).
  - **Setup:** see the tutorial, step 1.0.
  - **Snapper:** automatic snapshots of `/` (7 daily, 4 weekly, plus one before and after every apt run and one at each boot) and `/opt/docker` (6 hourly, 7 daily, 4 weekly). Backrest excludes `/opt/docker/.snapshots`.
  - **Boot:** the Acer firmware starts the fallback loader `EFI\BOOT\grubx64.efi`, not `EFI\debian`. Debconf `grub2/force_efi_extra_removable` is set, so every GRUB update refreshes both copies.
- **Backups off the SSD.** The Backrest (restic) repository lives on the HDD at `/mnt/hdd/backrest-backup`, mounted into the container at `/data/docker-backup` (moved 17 Nov 2026). An SSD failure no longer takes the data and its backup together; Google Drive keeps the off-site copy.
- **Host tuning** (tutorial step 1.2a), tested 2026-11-17 including a reboot:
  - **zswap with zstd** in front of the swapfile ([`scripts/zswap.conf`](docker/scripts/zswap.conf) in `/etc/tmpfiles.d`).
  - **UDP GRO forwarding for Tailscale** ([`scripts/udp-gro-forwarding.service`](docker/scripts/udp-gro-forwarding.service), enabled), because home is an exit node and subnet router.
  - **No Docker `live-restore`** (tried on 2026-11-17, removed the same day): with it, containers survive a Docker update, but every container that mounts the Docker socket (Dockhand, Nextcloud AIO mastercontainer and HaRP) keeps the old, dead socket and needs a restart. Without it, a Docker update simply restarts all containers.
  - **TCP BBR** (`/etc/sysctl.d/90-bbr.conf`, `tcp_bbr` in `/etc/modules-load.d/bbr.conf`). In a test with a 100 ms round trip and 1% packet loss it kept 46 Mbit/s where CUBIC fell to 1.6.
  - **`tcp_slow_start_after_idle = 0` and `tcp_notsent_lowat = 16384`** (`/etc/sysctl.d/90-tcp-tuning.conf`): connections keep their speed after a pause, and HTTP/2 can send urgent parts first. A container gets its own copy of these settings, so NPM, which sends every page to remote clients, sets them again under `sysctls:` in its compose file. BBR does carry into containers.
  - **AdGuard `upstream_mode: parallel`:** asks Cloudflare and Quad9 at once and uses the first answer (uncached lookups 21 ms on average instead of 25, worst case 35 ms instead of 67).
- **SSD writes, about 21 GB a day** (measured 2026-11-17). The biggest writer was Smart Plug, at 7–70 GB a day, until its SQLite fix (see [its folder](docker/smart-plug/)).
- **Updates and health alerts.** `unattended-upgrades` installs Debian security updates only and never reboots. [`scripts/reboot-needed.sh`](docker/scripts/reboot-needed.sh) tells the Kuma monitor "Home reboot needed" when a reboot is pending, and [`scripts/disk-health.sh`](docker/scripts/disk-health.sh) reports the disks to "Home disk health" (see the 05:10 job). Both are in `/usr/local/sbin`.
- **Reliability and hardening** (2026-11-19):
  - **SSH:** `/etc/ssh/sshd_config.d/10-hardening.conf` turns off root login and X11 forwarding. Password login stays on.
  - **The HDD can't stop a boot:** its fstab line has `nofail,x-systemd.device-timeout=30s`, and the Docker drop-in `/etc/systemd/system/docker.service.d/10-wait-for-hdd.conf` (`RequiresMountsFor=/mnt/hdd`) keeps Docker from starting apps on an empty `/mnt/hdd`. The disk health check alerts if the HDD isn't mounted.
  - **No Energy-Efficient Ethernet:** the Realtek NIC (r8169) dropped its link 65 times on 2026-11-18 with EEE on. [`scripts/nic-eee-off.service`](docker/scripts/nic-eee-off.service) (a oneshot running `ethtool --set-eee enp4s0f1 eee off`, enabled) turns it off at every boot; the link stays at 1 Gbit/s.
  - **Logs:** log2ram keeps `/var/log` in a 200 MB tmpfs (`SIZE=200M` in `/etc/log2ram.conf`) and copies it to disk nightly; the journal is capped at 60 MB (`/etc/systemd/journald.conf.d/size.conf`; at 100 MB the tmpfs was 76% full).
  - **Disk checks:** a monthly btrfs scrub and smartd self-tests on the HDD (`-s (S/../../7/02|L/../15/./02)` in `/etc/smartd.conf`); see the schedule below.
- **Fixes from the 2026-12-15 review:**
  - **The host resolves through AdGuard.** dhcpcd rewrote `/etc/resolv.conf` on every lease until Tailscale gave up managing it, so the server itself sent `*.yourdomain` to the Oracle gateway. `nohook resolv.conf` in `/etc/dhcpcd.conf` leaves the file to Tailscale: MagicDNS (100.100.100.100) answers tailnet names and passes everything else to AdGuard. If AdGuard is down, the server has no DNS, like every home device; the Oracle VM uses Oracle's resolver and doesn't depend on it.
  - **Boot order:** `auto enp4s0f1` (was `allow-hotplug`) in `/etc/network/interfaces`, so `networking.service` waits for the DHCP lease and Docker starts with an IPv4.
  - **Docker DNS:** `daemon.json` lists only AdGuard (`192.168.0.214`). The fallback `1.1.1.1` answered `*.yourdomain` with the Oracle IP whenever AdGuard restarted, and containers then got 403s from the gateway. Takes effect at the next Docker restart.
  - **AdGuard changes without a restart.** Each AdGuard restart left the phone (Private DNS over TLS) with no DNS at all for about five minutes until Android reconnected. Rewrites and rules now go through AdGuard's API as its own `api` user (password in `/root/.adguard-api`, helper `/usr/local/sbin/adgapi`, e.g. `adgapi POST /control/rewrite/add '{"domain":"x","answer":"y"}'`). Only the 02:30 cert reload still restarts AdGuard, and only after a certificate renewal.
  - **Wi-Fi off** (`nmcli radio wifi off`, it scanned every 7 minutes) and **ModemManager disabled** (no modem).
  - **No HDD spin-down:** `DISK_SPINDOWN_TIMEOUT_ON_AC="0 0"` in `/etc/tlp.conf`. The 20-minute timer had the HDD at 34,651 starts in 9,171 hours (baseline 2026-12-15).
  - **`vm.overcommit_memory = 1`** (`/etc/sysctl.d/90-redis-overcommit.conf`), as Redis asks.
  - **NPM passes the apps' own errors through** (`proxy_intercept_errors off` in `server_proxy.conf`): apps and sync clients read those replies. The error-pages sidecar still answers the errors nginx makes itself (the gateway 403s, 502/504 when an app is down) and no longer shows the internal host or client IP (`SHOW_DETAILS: "false"`).
  - **The deSEC token** is in `/root/.desec-token` (mode 600), not in the crontab, so it no longer lands in the host-config copy.
- **Global log rotation.** Logs are rotated for every container via `/etc/docker/daemon.json` (`local` driver, 2 × 2 MB).
- **No secrets in this repo.** Compose files only reference `${VAR}`; the values live in each stack's `.env` (mode 600, git-ignored), and Immich Drop's in its own `immich-drop.env` (Immich's `.env` is loaded into every Immich container). Copy `.env.example` → `.env` and fill it in. A few config files keep `<REDACTED_…>` placeholders.
- **Home Navidrome holds the music library**, at home and over Tailscale only (off the gateway since 2026-10-29). The Oracle VM's Navidrome was removed on 2026-12-13.

## Apps

| App | Folder | What it is | Reached via |
|---|---|---|---|
| [Nginx Proxy Manager](https://nginxproxymanager.com) | `nginx-proxy-manager` | Reverse proxy and SSL, plus [error-pages](https://github.com/tarampampam/error-pages) | host `80`, `443`, `81` |
| [AdGuard Home](https://adguard.com/adguard-home.html) | `adguardhome` | Network-wide DNS ad-blocking; DoT and HTTPS use NPM's cert. Includes [adguardhome-sync](https://github.com/bakito/adguardhome-sync) for the Oracle VM's AdGuard, paused behind the compose profile `oracle-replica` while that AdGuard is off | host network: DNS `53`, DoT `853`, UI `8880` / `8443` |
| [Dockhand](https://hub.docker.com/r/fnsys/dockhand) | `dockhand` | Web UI for managing the compose stacks | `dockhand:3000` |
| [Uptime Kuma](https://github.com/louislam/uptime-kuma) | `uptime-kuma` | Uptime monitoring | `uptime-kuma:3001` |
| [Backrest](https://github.com/garethgeorge/backrest) | `backrest` | Restic backup UI. It backs up a read-only btrfs snapshot of `/opt/docker` taken at 03:13 ([`scripts/backup-snapshot.sh`](docker/scripts/backup-snapshot.sh)), mounted at the same path, so every database matches its `-wal` file; a start hook refuses a snapshot older than 2 hours. The repository is on the HDD | `backrest:9898` |
| [Nextcloud AIO](https://github.com/nextcloud/all-in-one) | `nextcloud-aio` | Files, photos and office suite | AIO admin on host `8080`; Apache on host `11000` |
| [Immich](https://immich.app) | `immich` | Photo library with ML (OpenVINO), plus [immich-drop](https://github.com/nasogaa/immich-drop) for guest uploads | `immich_server:2283`, `immich_drop:8080` |
| [Navidrome](https://www.navidrome.org) | `navidrome` | Music streaming, plus [AudioMuse-AI](https://github.com/NeptuneHub/AudioMuse-AI) and `radio-relay` (re-streams HLS-only radio stations as MP3 for Navidrome's radio list, built locally) | `navidrome:4533`, `audiomuse-flask:8000`, `radio-relay:8080` |
| [Sure](https://github.com/we-promise/sure) | `sure` | Personal finance, behind the [Pipelock](https://github.com/luckyPipewrench/pipelock) egress proxy; `overrides/` holds a small Yahoo Finance fix mounted as an initializer | `sure-web:3000` |
| [SparkyFitness](https://github.com/CodeWithCJ/SparkyFitness) | `sparky-fitness` | Fitness and nutrition tracker | `sparkyfitness-frontend:80` |
| [Floppy](https://github.com/dannyvfilms/floppy) | `floppy` | Media tracker; custom AniList/SIMKL importers and four other code overrides are mounted in, so the image is pinned by digest (Floppy's `:latest` is a dev build) | `floppy:8000` |
| [Wardrowbe](https://github.com/Anyesh/wardrowbe) | `wardrowbe` | Wardrobe photos with AI tagging (OpenRouter) and daily outfit suggestions; NPM signs you in directly (forward-auth headers from `nginx-proxy-manager/data/nginx/custom/wardrowbe-auth.conf`) | `wardrobe-frontend:3000` |
| [Dynacat](https://github.com/panonim/dynacat) | `dynacat` | Dashboard / start page | `dynacat:8080` |
| [Last Glance](https://github.com/krelltunez/lastglance) | `lastglance` | "When did I last…" tracker | `lastglance:80` |
| [BentoPDF](https://github.com/alam00000/bentopdf) | `bentopdf` | Client-side PDF toolkit | `bentopdf:8080` |
| [SnapOtter](https://hub.docker.com/r/snapotter/snapotter) | `snapotter` | AI image editing (iGPU). Not running: container and image removed 2026-12-13, compose kept | `snapotter:1349` |
| [GPTWOL](https://github.com/Misterbabou/gptwol) | `gptwol` | Wake-on-LAN web UI. Not running: container removed 2026-12-16 (Home Assistant's Wake PC button does the job); compose and `appdata/` kept | host `5000` |
| [Home Assistant](https://www.home-assistant.io) | `homeassistant` | Smart home hub, host network. See [its section](#home-assistant) | host `8123` |
| [Zigbee2MQTT](https://www.zigbee2mqtt.io) | `zigbee2mqtt` | Zigbee network on the Zigbee stick; devices reach Home Assistant through MQTT discovery. The stack also runs [Mosquitto](https://mosquitto.org), the MQTT broker between them (Zigbee2MQTT can't run without it): password login, users `homeassistant` and `zigbee2mqtt` (hashes in `mosquitto/config/passwd`, git-ignored) | `zigbee2mqtt:8080`, `127.0.0.1:1883`, `mosquitto:1883` |
| [OpenThread Border Router](https://openthread.io/guides/border-router) | `otbr` | Thread network on the Thread stick, plus the [Matter server](https://github.com/matter-js/matterjs-server) for Matter devices; both host network | `127.0.0.1:8081` (REST), `127.0.0.1:8082` (web), `127.0.0.1:5580` (Matter) |
| Smart Plug | `smart-plug` | Local web UI for Tuya (LSC) smart plugs: switching, schedules, energy stats. Stopped since 2026-12-13 (Home Assistant took over the plugs); compose and `data/` kept. Image built from [ayhamo/LSC-Smart-Plug](https://github.com/ayhamo/LSC-Smart-Plug) | `smart-plug:8080` |
| EVE.js | `evejs` | Private game server, deployed with `manage.sh` from a release zip | host `26000`–`26003`, `5222`, `40110`–`40111` |
| W101 server | `w101server` | Private game server ([Imlight](https://github.com/Revive101/Imlight)), built with `setup.sh` | host `12000`, `12333`, `12500` |

### Home Assistant

[`docker/homeassistant`](docker/homeassistant/) runs Home Assistant Container (set up 2026-12-13). At `ha.yourdomain.dedyn.io` through NPM, and from outside through the Oracle gateway behind Pocket ID, so Google Home and Gemini can reach it (see below).

- **Host network.** Discovery (mDNS for ESPHome, Broadlink and Matter) and IPv6 multicast need it, so port 8123 is on the host and NPM forwards to `192.168.0.214:8123` with websockets on. Home Assistant trusts `X-Forwarded-For` from `proxy-net` (`172.25.0.0/16`) and from the Oracle VM's Tailscale IP (Traefik there overwrites the header), so it logs the real client for gateway visitors too. That setting lives in the UI (Settings → System → Network → HTTP server), not in `configuration.yaml`, which Home Assistant now ignores for `http:`. A changed HTTP setting is tried once and rolled back after five minutes unless it is confirmed.
- **Not privileged.** Bluetooth uses the built-in adapter through BlueZ: `/run/dbus` is mounted read-only and the container gets `NET_ADMIN` and `NET_RAW`. `bluetooth.service` on the host was masked during the server tuning and has been enabled again.
- **Tuya plugs.** The two LSC plugs are read with [Tuya Local](https://github.com/make-all/tuya-local), installed from the Marketplace as a custom repository (it is not in the Marketplace catalog, and custom repositories need GitHub connected in the Marketplace). Device type `smartplugv2_energyv2`: power on DP 19, voltage DP 20, current DP 18. Tuya plugs accept one local connection at a time, so the Smart Plug app is stopped. The plugs report no energy counter, so `sensor.fridge_energy` and `sensor.pc_energy` are Integral helpers over the power sensors (left Riemann sum, at least every 5 minutes). `sensor.fridge_cost` and `sensor.pc_cost` multiply them by `input_number.electricity_price`. All are in the energy dashboard.
- **History from the Smart Plug app.** The app's `energy.db` (5-second readings) went in as hourly long-term statistics: power as mean/min/max, energy and cost as running sums. Home Assistant's own sums were then raised by the app's totals with `recorder/adjust_sum_statistics`, so the totals continue without a jump. The app labels each reading with the device on the plug, so plug 1's history is split: the fridge sensors hold only the fridge (since 1 Dec), and the AC (16 Oct – 29 Nov) and the server (29 Nov – 1 Dec) are history-only statistics `smartplug:ac_*` and `smartplug:server_*`, listed as their own devices in the energy dashboard. When a plug moves to another appliance, that appliance gets its own energy and cost helpers.
- **Areas.** One floor, `Wohnung`, with four areas: Room (living, bedroom and office in one; the server, the router, Plug 2 (PC) and Bluetooth are here), Kitchen & Hallway (Plug 1 (Fridge)), Bathroom (windowless), Entrance (the landing with the lockable exit door). Planned spots for the Zigbee devices on order: both TRVZB valves on the Room radiators under the left and right windows (the bathroom radiator gets none), an SNZB-02D in the Room and one in the Bathroom, SNZB-04PR2 door/window sensors on the three Room windows and the exit door, the SNZB-05P leak sensor under the kitchen sink, the Broadlink RM4 mini in the Room facing the AC, and the Everything Presence Lite on top of the Room wardrobe.
- **Plug switches hidden.** The fridge and the PC must never be switched off by a stray tap or a voice command, so `switch.fridge_plug` and `switch.pc_plug` are hidden (they don't show on dashboards) and not exposed to voice assistants. They still work from the device page (Settings → Devices). The fridge plug's power-on state is `on`, so it comes back on after a power cut; the PC plug keeps `memory`. The plugs' other settings (countdown timer, child lock, overload protection, LED mode) are configuration entities on the device page.
- **Dashboard** (`main-dashboard`, the default since 2026-12-16; the automatic Overview stays at `/home`): one "Home" view in the `walnut` theme (`config/themes/walnut.yaml`, set as the default for light and dark mode with `frontend.set_theme`; fonts Fraunces and Plus Jakarta Sans loaded from Google Fonts as a dashboard resource). Sections are islands (`walnut-island` in `walnut-parts.yaml`): a greeting with alert chips (`walnut-chip`) across the top, then Usage and Costs, Gaming PC, Room, Fridge and Bathroom. It has power now for both plugs, a **Compressor** tile for the fridge (running or not, and since when; a Threshold helper `binary_sensor.fridge_compressor` that is on above 30 W, so the 15 W door light doesn't count), a **Wake PC** button that asks for confirmation first and shows whether the PC is on (the Ping integration pings `192.168.0.213` every 30 seconds into `binary_sensor.gaming_pc_online`; the card's `pc-status` theme in `config/themes/` colours it green when on and red when off), a **Costs** list, and one energy chart per device with a day/week/month picker. The button comes from HA's Wake on LAN integration (the PC's MAC, broadcast to `192.168.0.255` port 9) and is not exposed to voice assistants or Google. The Costs list is a native entities card: a **Show** picker (`input_select.cost_view`: Both, PC, Fridge), then today, this week and this month, a divider, then month projection and total logged, each as "kWh · €". Each row is a template helper (`sensor.pc_usage_today`, `_this_week`, `_this_month`, `_projection`, `_total`, the same for `fridge` and `both`) that multiplies kWh by `input_number.electricity_price`. The kWh come from eight utility meters (`sensor.pc_energy_today`, `_this_week`, `_this_month`, `_total`, the same for the fridge), filled from the long-term statistics when they were made, so the totals include the Smart Plug app's history. The projection is this month so far plus the last 7 days' daily average (`sensor.pc_energy_last_7_days`, `sensor.fridge_energy_last_7_days`) for the days left.
- **Plug names.** The plugs are named after the hardware, with the device they feed in brackets: Plug 1 (Fridge) and Plug 2 (PC). Entity IDs stay `sensor.fridge_plug_*` and `sensor.pc_plug_*` so history is kept. If a plug moves to another device, rename it and add a new energy helper for the new device; the old helper keeps the old device's history in the chart, the same way plug 1's AC and Server history is kept.
- **Google Home and Gemini** (no Google speaker needed, only the phone's Google Home and Gemini apps). HA's manual `google_assistant` integration with a personal Google Home Developer project, linked as a cloud-to-cloud integration. Google's servers call `/api/google_assistant` and `/auth/token`, the only two paths that skip Pocket ID on the gateway, and the only ones Google's networks may reach there (everything else answers them 403). Both refuse requests without a valid HA token. The account link itself goes through `/auth/authorize` in your browser, behind Pocket ID. A service account in the same Google project (HomeGraph API, key in `config/google_service_account.json`, mode 600 and git-ignored) lets HA push state changes and ask Google to re-sync devices. Only entities listed under `entity_config` are shared (`expose_by_default: false`), and the plug switches are never shared.
- **Zigbee and Thread** (set up 2026-12-16). Two SONOFF Dongle Plus MG24 sticks, both passed in by their `/dev/serial/by-id/` paths because `ttyUSB0` and `ttyUSB1` can swap after a reboot.
  - **Zigbee stick** (EmberZNet 9.1.1, in a USB 3 port): Zigbee2MQTT with adapter `ember`, 115200 baud, flow control off, channel 25 (furthest from Wi-Fi channels 1, 6 and 11; changing it means pairing every device again). Its MQTT password is in `data/secret.yaml` and the config file only points to it. The pairing page is `zigbee.yourdomain.dedyn.io` through NPM, LAN and Tailscale only (the gateway answers 404), with no login of its own. Home Assistant's MQTT integration connects to `127.0.0.1:1883` as `homeassistant`.
  - **Thread stick** (OpenThread RCP 2.4.4, in the USB 2 port): the border router talks to it at 115200 baud with flow control off, the only speed Sonoff builds for this stick. Home Assistant's OpenThread Border Router integration created the Thread network (channel 15) and it is the preferred network, so the phone app can add Matter-over-Thread devices. The host reaches Thread devices directly over `wpan0`, so no extra sysctls are needed. The border router keeps the router's IPv6 prefix for the LAN and only announces a route to the Thread prefix.
  - **Border router firewall rules.** Its start script adds iptables rules on the host (FORWARD accept for the LAN interface, a NAT64 masquerade and the `OT_FORWARD_INGRESS` chain). A normal stop removes them; after a kill they stay until the next start.
  - **Matter server** listens on `127.0.0.1:5580` only, because its websocket has no login and controls every Matter device, the door lock included.
- **Backups.** Home Assistant makes its own backup daily at 02:45 to `config/backups/` (3 kept, not encrypted: the Backrest repository is), and Backrest picks it up at 03:15 with the rest of `config/`.

## Oracle Cloud VM

A second, public-facing server runs on Oracle Cloud's Always Free tier (ARM, 2 OCPU, 12 GB RAM). It hosts what must stay reachable from the internet: Pangolin (Traefik with Pocket ID passkey login) as the public gateway, which also publishes chosen home apps, while the data stays at home. Public DNS sends `*.yourdomain.dedyn.io` to the VM; the home AdGuard keeps sending home devices straight to the home server. SSH and every admin UI are reachable over Tailscale only. A Tailscale ACL lets the VM reach only NPM's port 443 at home, and NPM answers the VM with `403` for every app not on its published list ([`http_top.conf`](docker/nginx-proxy-manager/data/nginx/custom/http_top.conf)). Setup, security layers and host configuration are in **[oracle/README.md](oracle/README.md)**.

## Scheduled jobs (home server)

All times Europe/Berlin, checked against the jobs' real run times. Apps that schedule in UTC run one hour earlier on the clock in winter (shown in brackets). Every app dump finishes before Backrest at 03:15, so Backrest always picks up last night's copies. The Oracle VM has its own schedule in [oracle/README.md](oracle/README.md).

| When | Job | Runs from |
|---|---|---|
| Every 30 min (:13, :43) | deSEC DynDNS update of the home IP, with an Uptime Kuma heartbeat. If the IPv4 or IPv6 lookup fails, it sends `preserve` for that address: deSEC deletes a record when the value is empty, which removed the IPv4 record on 2026-11-18 while the server's network link kept dropping. If both lookups fail it sends nothing, skips the Kuma push and logs "both IP lookups failed" | root crontab |
| Every minute | Oracle gateway check: opens Pangolin's dashboard on the VM and the Oracle Kuma's start page, and pushes to the home Kuma monitor "Oracle gateway (Pangolin)" only when both answer, so a dead Oracle Kuma also alerts (replaced the phone DNS failover, `scripts/dns-failover.py`, kept on disk) | user crontab |
| Every minute | Heartbeat to the Uptime Kuma on the Oracle VM, sent only while the home Kuma answers (silence there = home, its internet or its Kuma down) | user crontab |
| 23:55 | log2ram copies `/var/log` from RAM to disk | systemd timer |
| 00:00 Mon–Fri (23:00 Sun–Thu) | Sure: stock price import | Sure (UTC) |
| 00:00 on the 1st | Backrest prune and check; the check also reads back 5% of the stored data, a different part each month | Backrest |
| 01:40 on the 1st | btrfs scrub of `/`: reads every block and checks it against its checksum (about 40 s); the disk health check reports the result | root crontab |
| Sun 02:00, 15th 02:00 | SMART self-test of the HDD: short every Sunday, long on the 15th (the NVMe has no self-test) | smartd |
| 01:00 | Dockhand: check all containers for updates (no auto-install) and cleanups; Mondays also prune unused images | Dockhand |
| 01:10 (00:10) | SparkyFitness full backup | SparkyFitness (UTC) |
| 01:30 | Floppy: AniList and SIMKL import | Floppy |
| 02:30 | AdGuard cert reload: restarts AdGuard if NPM renewed the certificate (`adguardhome/cert-reload.sh`) | user crontab |
| 02:37 | Floppy database snapshot, 7 kept (`floppy/backups/database/`) | Floppy |
| 02:40 (01:40) | Immich database dump, 7 kept (`immich/library/backups/`) | Immich (UTC) |
| 02:45 | Home Assistant backup to `homeassistant/config/backups/`, 3 kept | Home Assistant |
| 02:50 | Sure database dump, 7 days kept (`sure/backup-db.sh`) | user crontab |
| 02:55 | Wardrowbe database dump, 7 days kept (`wardrowbe/backup-db.sh`) | user crontab |
| 03:05 | Host config copy: all of `/etc` (no password hashes), every crontab, `/usr/local` scripts, public SSH keys, package lists and a system summary into `/opt/docker/host-config` (root only), so Backrest backs up the host's setup too; pushes to the Kuma monitor "Host config copy" ([`scripts/host-config-backup.sh`](docker/scripts/host-config-backup.sh), installed in `/usr/local/sbin`) | root crontab |
| 03:13 | Read-only btrfs snapshot of `/opt/docker` at `/srv/backup-snap/docker` for Backrest, replacing last night's ([`scripts/backup-snapshot.sh`](docker/scripts/backup-snapshot.sh), installed in `/usr/local/sbin`) | root crontab |
| 03:15 | Backrest backup of that snapshot (7 daily, 4 weekly, 6 monthly). The plan's schedule uses the local clock: a Backrest update read the old `CLOCK_UTC` literally and ran it at 04:15 from 2026-12-12 to 12-15 | Backrest |
| 04:00 | rclone: Backrest repository (`/mnt/hdd/backrest-backup`) → Google Drive | root crontab |
| 04:20 (03:20) | Nextcloud AIO backup to `/mnt/hdd/nextcloud-backup` | Nextcloud AIO (UTC) |
| 05:00 | rclone: Nextcloud AIO backup → Google Drive | root crontab |
| 05:10 | Disk health: SMART, the last self-test, NVMe wear, btrfs errors and the last scrub, free space (alert at 85%), and that the HDD is mounted → Kuma monitor "Home disk health" ([`scripts/disk-health.sh`](docker/scripts/disk-health.sh)) | root crontab |
| Mon 05:15 | radio-relay: tests the relay (health, every station, Navidrome → relay); on the first Monday of the month it first rebuilds it with `--pull` (newest Alpine, ffmpeg, Python) and rolls back if the test fails. Pushes to the Kuma monitor "Radio relay check" (8-day interval) ([`navidrome/radio-relay-rebuild.sh`](docker/navidrome/radio-relay-rebuild.sh)) | user crontab |
| 05:30 | Backup check: Immich, SparkyFitness and Floppy dumps, the Backrest snapshot and the Nextcloud AIO backup must be under 26 h old; each reports to its own Uptime Kuma push monitor (`scripts/backup-check.sh`) | user crontab |
| 06:00–07:00 | Debian security updates (`unattended-upgrades`, no reboot, with a Snapper snapshot before and after) | apt timer |
| 07:30 and at boot | Reboot check → Kuma monitor "Home reboot needed" ([`scripts/reboot-needed.sh`](docker/scripts/reboot-needed.sh)) | root crontab |
| Weekly | `apt upgrade` for everything else | by hand |

## Decisions

Choices made along the way that are still in force, so they aren't argued again. Dates are when they were made.

- **Immich machine learning stays at home** (2026-10-29). Tested on the Oracle VM with the same models: identical results, about 10 times slower (no GPU there).
- **SnapOtter dropped** (2026-11-10). Its AI can't run apart from the app and has no Intel GPU support. The compose file is kept.
- **What the gateway publishes** is listed in [oracle/README.md](oracle/README.md). Kept off on purpose: Navidrome (its `/rest` API sends the account password with every request), and Immich Drop (guests without an account can't pass Pocket ID). Home Assistant was published on 2026-12-13, behind Pocket ID, only so Google Home and Gemini can control it.
- **No Pocket ID login inside Immich** (2026-10-29). Immich keeps its own password plus the gateway's login bans. A plan to move Immich, Nextcloud and SparkyFitness to Pocket ID logins with password login off is researched but not set up. Pocket ID in front of the whole app (the phone apps show a client certificate on their own `-app` names instead, 2026-12-22) and Nextcloud's `token_auth_enforced` (2026-12-13) cover the same risk.
- **Nextcloud through the gateway:** files, sync, the web UI, thumbnails and avatars work; office editing in the phone app stops at Pocket ID. Accepted.
- **Navidrome's `ND_REVERSEPROXYWHITELIST` stays unset** (2026-12-15). It would show real client IPs, but it also makes Navidrome trust a `Remote-User` login header, which NPM passes through from clients: anyone on the LAN or Tailscale could log in as any user.
- **Pangolin's `/api/v1` stays public** (2026-10-29), as in most Reddit setups behind CrowdSec. Revisit if a Pangolin API advisory appears.
- **Declined:** SSH key-only login and a Backrest login at home (both are LAN and Tailscale only).
- **Kept for now:** the Oracle keepalive container (until real load is measured) and the stopped Smart Plug app (compose and data).
- **Not decided yet:** OnlyOffice on the Oracle VM in place of Nextcloud AIO's Collabora (the plan: a shared JWT secret with Nextcloud, gateway or Tailscale-only).

## Maintenance notes

- **Bulk updates touch running stacks only.** Take the services from `docker ps --filter label=com.docker.compose.project.working_dir=/opt/docker/<dir>` and run `docker compose up -d --no-deps --no-build <services>`. `docker compose ps --services` also lists stopped stacks: on 2026-12-11 that started two stopped apps. Skip Nextcloud AIO (it updates itself) and images pinned to a major version.
- **Kuma push monitors for daily or weekly jobs have 0 retries** (both servers, 2026-12-15). With retries, a "down" push only turned the monitor yellow, and a failed weekly job would have alerted after three weeks. Only the minute heartbeats keep retries.
- **Uptime Kuma's DNS cache (nscd) is off** on both servers (Settings → General). With it on, a recreated container's new IP was ignored for an hour and its monitor showed `EHOSTUNREACH` to the old IP. A Kuma update or a restored database can turn it back on.
- **Root on the home server** (no passwordless sudo): `docker run --rm --entrypoint chroot -v /:/host alpine:latest /host <cmd>`. systemd can't be reached from there, so use `docker run --rm --privileged --pid=host alpine:latest nsenter -t 1 -m -u -i -n -p -- systemctl ...`.
- **APIs instead of web logins:**
  - Pangolin: `/usr/local/sbin/pangapi METHOD /v1/...` on the VM (integration API on port 3003, Docker network only, API reference in `config/openapi.yaml`).
  - Dockhand: `~/.local/bin/dhapi`.
  - Home Assistant: `~/.local/bin/haapi` for REST, `haapi ws '{json}'` for one websocket command.
  - Navidrome: `docker exec navidrome /app/navidrome <user|scan|backup|...>`.
  - Each helper reads its token from a mode-600 file under `~/.config/claude/` (`/root/...` for Pangolin).
- **Gateway caveats:** Nextcloud AIO may reset `trusted_proxies` on an update (check with `occ config:system:get trusted_proxies`). The home AdGuard rules include home's current IPv6 `/64`; if the prefix changes, the phone at home takes the gateway for published names until the rule is updated.

## Things you must adapt

- **Domain.** Use your own instead of `yourdomain.dedyn.io`.
- **Server IP.** Defaults to `192.168.0.214`. It appears in `/etc/docker/daemon.json`, in `w101server/setup.sh` and in the NPM hosts for the host-network apps.
- **Storage paths.** Bulk storage is mounted at `/mnt/hdd/...` (Immich ML cache, Nextcloud data, music, SnapOtter models). Point these at your own disks.
- **Intel iGPU.** Immich, Nextcloud and SnapOtter mount `/dev/dri`. Remove those lines if your server has no iGPU.
- **AdGuard cert ID.** The AdGuard `cert-sync` reads NPM cert folder `npm-5`. On a new NPM install the number will differ (see the tutorial).
