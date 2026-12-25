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
- **Tailscale clients keep their real IP in NPM.** Tailscale masquerades the traffic it forwards, so NPM would see every Tailscale client as the `proxy-net` gateway, and the per-IP rules in `http_top.conf` would stop working. [`scripts/tailscale-docker-realip.service`](docker/scripts/tailscale-docker-realip.service) exempts traffic going into Docker networks.
- **Hardened containers.** Where an image allows it, services run with `no-new-privileges` and `cap_drop: ALL`, adding back only the capabilities they need (each block is commented in its compose). Uptime Kuma has no Docker socket mount.
- **Backups.** Each app dumps its own database at night, then Backrest (restic) backs up a read-only btrfs snapshot of `/opt/docker` to a second disk, and rclone copies that to Google Drive. See [Scheduled jobs](#scheduled-jobs-home-server).
- **Global log rotation.** Logs are rotated for every container via `/etc/docker/daemon.json` (`local` driver, 2 × 2 MB per container).
- **No secrets in this repo.** Compose files only reference `${VAR}`. The values live in each stack's git-ignored `.env`. Copy `.env.example` → `.env` and fill it in. A few config files keep `<REDACTED_…>` placeholders.

## Host setup

Debian on a laptop with an SSD for the system and apps and an HDD for bulk data. The tutorial has the commands (steps 1.0 to 1.2a).

- **btrfs with zstd compression** on the SSD, with one subvolume per area. Snapper takes automatic snapshots of `/` and `/opt/docker`, so one broken app can be rolled back without touching the rest.
- **The HDD can't stop a boot.** Its fstab line has `nofail,x-systemd.device-timeout=30s`. A Docker drop-in with `RequiresMountsFor=/mnt/hdd` keeps apps from starting on an empty folder.
- **DNS goes through AdGuard only,** for the host and for containers. The public DNS sends `*.yourdomain` to the Oracle gateway, so a public resolver as fallback would send local traffic there. If AdGuard is down, the server has no DNS.
- **AdGuard changes go through its API,** because a restart can leave phones that use Private DNS offline for minutes.
- **Network:** TCP BBR, no slow start after idle, and [UDP GRO forwarding](docker/scripts/udp-gro-forwarding.service) for Tailscale. NPM sets the TCP options again under `sysctls:`, because containers don't inherit all of them. [`nic-eee-off.service`](docker/scripts/nic-eee-off.service) turns off Energy-Efficient Ethernet, which made the Realtek network card drop its link.
- **Memory:** [zswap with zstd](docker/scripts/zswap.conf) in front of an 8 GB swapfile, and `vm.overcommit_memory = 1` for Redis.
- **Less disk wear:** log2ram keeps `/var/log` in RAM and saves it nightly. The HDD doesn't spin down, because constant restarts wear it more.
- **No Docker `live-restore`.** With it, containers that mount the Docker socket (Dockhand, Nextcloud AIO) lose Docker after every Docker update until they restart.
- **SSH** allows no root login and no X11 forwarding.
- **Updates:** Debian security updates install themselves and never reboot. [`reboot-needed.sh`](docker/scripts/reboot-needed.sh) and [`disk-health.sh`](docker/scripts/disk-health.sh) report to Uptime Kuma.

## Apps

| App | Folder | What it is | Reached via |
|---|---|---|---|
| [Nginx Proxy Manager](https://nginxproxymanager.com) | `nginx-proxy-manager` | Reverse proxy and SSL, plus [error-pages](https://github.com/tarampampam/error-pages) | host `80`, `443`, `81` |
| [AdGuard Home](https://adguard.com/adguard-home.html) | `adguardhome` | Network-wide DNS ad-blocking. DoT and HTTPS use NPM's cert. Optional: [adguardhome-sync](https://github.com/bakito/adguardhome-sync) for a second AdGuard, behind the compose profile `oracle-replica` | host network: DNS `53`, DoT `853`, UI `8880` / `8443` |
| [Dockhand](https://hub.docker.com/r/fnsys/dockhand) | `dockhand` | Web UI for managing the compose stacks | `dockhand:3000` |
| [Uptime Kuma](https://github.com/louislam/uptime-kuma) | `uptime-kuma` | Uptime monitoring | `uptime-kuma:3001` |
| [Backrest](https://github.com/garethgeorge/backrest) | `backrest` | Restic backup UI. It backs up a read-only btrfs snapshot of `/opt/docker` taken at 03:13 ([`scripts/backup-snapshot.sh`](docker/scripts/backup-snapshot.sh)), mounted at the same path, so every database matches its `-wal` file. A start hook refuses a snapshot older than 2 hours. The repository is on the HDD | `backrest:9898` |
| [Nextcloud AIO](https://github.com/nextcloud/all-in-one) | `nextcloud-aio` | File sync with an office suite | AIO admin on host `8080`, Apache on host `11000` |
| [Immich](https://immich.app) | `immich` | Photo library with ML (OpenVINO), plus [immich-drop](https://github.com/nasogaa/immich-drop) for guest uploads | `immich_server:2283`, `immich_drop:8080` |
| [Navidrome](https://www.navidrome.org) | `navidrome` | Music streaming, plus [AudioMuse-AI](https://github.com/NeptuneHub/AudioMuse-AI) and `radio-relay` (re-streams HLS-only radio stations as MP3 for Navidrome's radio list, built locally) | `navidrome:4533`, `audiomuse-flask:8000`, `radio-relay:8080` |
| [Sure](https://github.com/we-promise/sure) | `sure` | Personal finance, behind the [Pipelock](https://github.com/luckyPipewrench/pipelock) egress proxy. `overrides/` holds a small Yahoo Finance fix mounted as an initializer | `sure-web:3000` |
| [SparkyFitness](https://github.com/CodeWithCJ/SparkyFitness) | `sparky-fitness` | Fitness and nutrition tracker | `sparkyfitness-frontend:80` |
| [Floppy](https://github.com/dannyvfilms/floppy) | `floppy` | Media tracker, with my own AniList, SIMKL and ListenBrainz importers mounted in. The image is pinned by digest, because the overrides must match its code | `floppy:8000` |
| [Wardrowbe](https://github.com/Anyesh/wardrowbe) | `wardrowbe` | Wardrobe photos with AI tagging (OpenRouter) and daily outfit suggestions. NPM signs you in directly (forward-auth headers from `nginx-proxy-manager/data/nginx/custom/wardrowbe-auth.conf`) | `wardrobe-frontend:3000` |
| [Dynacat](https://github.com/panonim/dynacat) | `dynacat` | Dashboard / start page | `dynacat:8080` |
| [BentoPDF](https://github.com/alam00000/bentopdf) | `bentopdf` | Client-side PDF toolkit | `bentopdf:8080` |
| [Home Assistant](https://www.home-assistant.io) | `homeassistant` | Smart home hub, host network. See [its section](#home-assistant) | host `8123` |
| [Zigbee2MQTT](https://www.zigbee2mqtt.io) | `zigbee2mqtt` | Zigbee network on the Zigbee stick. Devices reach Home Assistant through MQTT discovery. The stack also runs [Mosquitto](https://mosquitto.org), the MQTT broker between them (Zigbee2MQTT can't run without it): password login, users `homeassistant` and `zigbee2mqtt` (hashes in `mosquitto/config/passwd`, git-ignored) | `zigbee2mqtt:8080`, `127.0.0.1:1883`, `mosquitto:1883` |
| [OpenThread Border Router](https://openthread.io/guides/border-router) | `otbr` | Thread network on the Thread stick, plus the [Matter server](https://github.com/matter-js/matterjs-server) for Matter devices. Both use the host network | `127.0.0.1:8081` (REST), `127.0.0.1:8082` (web), `127.0.0.1:5580` (Matter) |
| EVE.js | `evejs` | Private game server, deployed with `manage.sh` from a release zip. Not always running | host `26000`–`26003`, `26400`, `5222`, `40110`–`40111` |
| W101 server | `w101server` | Private game server ([Imlight](https://github.com/Revive101/Imlight)), built with `setup.sh`. Not always running | host `12000`, `12333`, `12500` |

### Home Assistant

[`docker/homeassistant`](docker/homeassistant/) runs Home Assistant Container on the host network, which device discovery needs. NPM forwards to port 8123 with websockets on.

- **Trusted proxies.** Home Assistant must trust `proxy-net` (`172.25.0.0/16`) and, for the gateway, the Oracle VM's Tailscale IP. That is set in the UI (Settings → System → Network → HTTP server). `configuration.yaml` is ignored for `http:`.
- **Not privileged.** Bluetooth works through the host's BlueZ: `/run/dbus` is mounted read-only and the container gets `NET_ADMIN` and `NET_RAW`.
- **Zigbee and Thread** use two SONOFF Dongle Plus MG24 sticks, passed in by their `/dev/serial/by-id/` paths because `ttyUSB` numbers can swap after a reboot.
  - **Zigbee:** Zigbee2MQTT with adapter `ember` at 115200 baud and flow control off. Pick the channel before pairing, because changing it means pairing every device again. The web page has no login of its own, so it's reachable from the LAN and Tailscale only.
  - **Thread:** the OpenThread border router, also at 115200 baud without flow control. Home Assistant created the Thread network. The border router adds its own iptables rules on the host.
  - **Matter server:** listens on `127.0.0.1` only, because its websocket has no login.
- **Smart plugs** (Tuya) run locally through [Tuya Local](https://github.com/make-all/tuya-local). These plugs report power but no energy counter, so Integral helpers turn power into kWh for the energy dashboard. Plugs that must stay on are hidden from dashboards and not exposed to voice assistants.
- **Dashboard.** The themes are in [`config/themes`](docker/homeassistant/config/themes/). The chores page uses my [Chores Card](https://github.com/ayhamo/chores-card) with the Home Keeper integration.
- **Wake on LAN.** A button wakes the PC, and the Ping integration shows whether it's on.
- **Google Home and Gemini** use the manual `google_assistant` integration with a personal Google Home Developer project. Google reaches only `/api/google_assistant` and `/auth/token` through the gateway, and both need a valid Home Assistant token. Only the entities listed under `entity_config` are shared.
- **Backups.** Home Assistant writes its own backup every night to `config/backups/`, and Backrest picks it up.

## Oracle Cloud VM

A second, public-facing server runs on Oracle Cloud's Always Free tier (ARM, 2 OCPU, 12 GB RAM). It runs the public gateway: Pangolin (Traefik) with Pocket ID passkey login publishes chosen home apps, while the data stays at home. Public DNS sends `*.yourdomain.dedyn.io` to the VM, while the home AdGuard keeps sending home devices straight to the home server. SSH and every admin UI are reachable over Tailscale only. A Tailscale ACL lets the VM reach only NPM's port 443 at home, and NPM answers the VM with `403` for every app not on its published list ([`http_top.conf`](docker/nginx-proxy-manager/data/nginx/custom/http_top.conf)). Setup, security layers and host configuration are in **[oracle/README.md](oracle/README.md)**.

## Scheduled jobs (home server)

All times Europe/Berlin. Apps that schedule in UTC run one hour earlier on the clock in winter (shown in brackets). Every app dump finishes before Backrest at 03:15, so Backrest always picks up last night's copies. The Oracle VM has its own schedule in [oracle/README.md](oracle/README.md).

| When | Job | Runs from |
|---|---|---|
| Every 30 min (:13, :43) and 1 min after a reboot | deSEC DynDNS update of the home IP, with an Uptime Kuma heartbeat. If one IP lookup fails, it sends `preserve` for that address, because deSEC deletes a record when the value is empty | root crontab |
| Every minute | Oracle gateway check: opens Pangolin's dashboard on the VM and the Oracle Kuma's start page, and pushes to the home Kuma monitor "Oracle gateway (Pangolin)" only when both answer | user crontab |
| Every minute | Heartbeat to the Uptime Kuma on the Oracle VM, sent only while the home Kuma answers (silence there = home, its internet or its Kuma down) | user crontab |
| 23:55 | log2ram copies `/var/log` from RAM to disk | systemd timer |
| 00:00 Mon–Fri (23:00 Sun–Thu) | Sure: stock price import | Sure (UTC) |
| 00:00 on the 1st | Backrest prune and check. The check also reads back 5% of the stored data, a different part each month | Backrest |
| 01:40 on the 1st | btrfs scrub of `/`: reads every block and checks it against its checksum. The disk health check reports the result | root crontab |
| Sun 02:00, 15th 02:00 | SMART self-test of the HDD: short every Sunday, long on the 15th (the NVMe has no self-test) | smartd |
| 01:00 | Dockhand: check all containers for updates (no auto-install) and cleanups. Mondays also prune unused images | Dockhand |
| 01:10 (00:10) | SparkyFitness full backup | SparkyFitness (UTC) |
| 01:30 | Floppy: AniList and SIMKL import | Floppy |
| 02:30 | AdGuard cert reload: restarts AdGuard if NPM renewed the certificate (`adguardhome/cert-reload.sh`) | user crontab |
| 02:37 | Floppy database snapshot, 7 kept (`floppy/backups/database/`) | Floppy |
| 02:40 (01:40) | Immich database dump, 7 kept (`immich/library/backups/`) | Immich (UTC) |
| 02:45 | Home Assistant backup to `homeassistant/config/backups/`, 3 kept | Home Assistant |
| 02:50 | Sure database dump, 7 days kept (`sure/backup-db.sh`) | user crontab |
| 02:55 | Wardrowbe database dump, 7 days kept (`wardrowbe/backup-db.sh`) | user crontab |
| 03:05 | Host config copy: all of `/etc` (no password hashes), every crontab, `/usr/local` scripts, public SSH keys, package lists and a system summary into `/opt/docker/host-config` (root only), so Backrest backs up the host's setup too. It pushes to the Kuma monitor "Host config copy" ([`scripts/host-config-backup.sh`](docker/scripts/host-config-backup.sh), installed in `/usr/local/sbin`) | root crontab |
| 03:13 | Read-only btrfs snapshot of `/opt/docker` at `/srv/backup-snap/docker` for Backrest, replacing last night's ([`scripts/backup-snapshot.sh`](docker/scripts/backup-snapshot.sh), installed in `/usr/local/sbin`) | root crontab |
| 03:15 | Backrest backup of that snapshot (7 daily, 4 weekly, 6 monthly) | Backrest |
| 04:00 | rclone: Backrest repository (`/mnt/hdd/backrest-backup`) → Google Drive | root crontab |
| 04:20 (03:20) | Nextcloud AIO backup to `/mnt/hdd/nextcloud-backup` | Nextcloud AIO (UTC) |
| 05:00 | rclone: Nextcloud AIO backup → Google Drive | root crontab |
| 05:10 | Disk health: SMART, the last self-test, NVMe wear, btrfs errors and the last scrub, free space (alert at 85%), and that the HDD is mounted → Kuma monitor "Home disk health" ([`scripts/disk-health.sh`](docker/scripts/disk-health.sh)) | root crontab |
| Mon 05:15 | radio-relay: tests the relay (health, every station, Navidrome → relay). On the first Monday of the month it first rebuilds it with `--pull` (newest Alpine, ffmpeg, Python) and rolls back if the test fails. Pushes to the Kuma monitor "Radio relay check" (8-day interval) ([`navidrome/radio-relay-rebuild.sh`](docker/navidrome/radio-relay-rebuild.sh)) | user crontab |
| 05:30 | Backup check: last night's app dumps, the Backrest snapshot and the Nextcloud AIO backup must be under 26 h old. Each reports to its own Uptime Kuma push monitor (`scripts/backup-check.sh`) | user crontab |
| 06:00–07:00 | Debian security updates (`unattended-upgrades`, no reboot, with a Snapper snapshot before and after) | apt timer |
| 07:30 and at boot | Reboot check → Kuma monitor "Home reboot needed" ([`scripts/reboot-needed.sh`](docker/scripts/reboot-needed.sh)) | root crontab |
| Weekly | `apt upgrade` for everything else | by hand |

## Design choices

- **What the gateway publishes** is listed in [oracle/README.md](oracle/README.md). Two apps stay off it on purpose: Navidrome, whose API sends the account password with every request, and Immich Drop, whose guests have no account to pass Pocket ID with.
- **Phone apps use a client certificate** on their own `-app` names, because they can't get past the Pocket ID page.
- **Immich keeps its own login** behind the gateway, without Pocket ID inside the app.
- **Immich machine learning stays at home.** On the Oracle VM it gave the same results about 10 times slower, because there is no GPU.
- **Navidrome's `ND_REVERSEPROXYWHITELIST` stays unset.** It would show real client IPs, but Navidrome would also trust a `Remote-User` header from anyone on the LAN.
- **Nextcloud office editing in the phone app** doesn't work through the gateway. Files, sync and the web UI do.

## Maintenance notes

- **Bulk updates touch running stacks only.** Take the services from `docker ps --filter label=com.docker.compose.project.working_dir=/opt/docker/<dir>` and run `docker compose up -d --no-deps --no-build <services>`. `docker compose ps --services` also lists stopped stacks and would start them. Skip Nextcloud AIO (it updates itself) and images pinned to a major version.
- **Reload a container's config** with `docker exec <name> kill -HUP 1`. `docker kill` marks the container as stopped by the user, so it stays off after a reboot.
- **Uptime Kuma:** give push monitors for daily or weekly jobs 0 retries, or a failure only turns them yellow. Keep the DNS cache (Settings → General) off, or a recreated container shows `EHOSTUNREACH` for up to an hour.
- **Nextcloud AIO** may reset `trusted_proxies` on an update. Check with `occ config:system:get trusted_proxies`.
- **AdGuard's gateway rules** include the home IPv6 `/64`. If the provider changes that prefix, update the rules.

## Things you must adapt

- **Domain.** Use your own instead of `yourdomain.dedyn.io`.
- **Server IP.** Defaults to `192.168.0.214`. It appears in `/etc/docker/daemon.json`, in `w101server/setup.sh` and in the NPM hosts for the host-network apps.
- **Storage paths.** Bulk storage is mounted at `/mnt/hdd/...` (Immich ML cache, Nextcloud data, music). Point these at your own disks.
- **Intel iGPU.** Immich and Nextcloud mount `/dev/dri`. Remove those lines if your server has no iGPU.
- **AdGuard cert ID.** The AdGuard `cert-sync` reads NPM cert folder `npm-5`. On a new NPM install the number will differ (see the tutorial).
