# Oracle Cloud VM (Always Free)

A second, public-facing server next to the home server: an Oracle Cloud **Always Free** ARM VM (2 OCPU, 12 GB RAM, 50 GB btrfs boot disk, Ubuntu 24.04 aarch64). It runs the public gateway (Pangolin with Pocket ID login), which publishes chosen home apps, and an Uptime Kuma that watches home from outside. The home server keeps the data. Compose files live under [`docker/`](docker/), which mirrors `/opt/docker/` on the VM.

## Security layout

```
 Internet ─► ① Oracle security list: TCP 80, 443 + UDP 41641 (Tailscale) only. No SSH.
          ─► ② VM firewall (iptables): SSH only on tailscale0; CrowdSec bans first,
               then 80/443 only from DE, KW and Google (GeoIP)
          ─► ③ Docker: Traefik (Pangolin) 80/443 public; admin UIs on the Tailscale IP,
               their links Tailscale-only + Pocket ID login
 Tailscale ─► ④ ACL: the VM is tag:oracle and may reach only the home server's NPM
                 (TCP 443); member devices (PC, phone, home server) may reach it
 Home NPM  ─► ⑤ requests from the VM get 403 unless the app is on the published list
```

- **Cost guards (Oracle account):** a quota policy caps everything at the Always Free amounts, and a budget of EUR 1 alerts at 1 % actual or forecast spending. The free A1 allowance is 2 OCPU / 12 GB, although the console's banner may still show 4 / 24.
- **Least privilege:** the CLI runs as an API-key-only user that may manage only one compartment and read costs. The admin account uses MFA and is kept out of day-to-day work.
- **SSH:** key only, user `ubuntu`, no root, no X11, reachable over Tailscale only. One key per device.

## Public web protection (CrowdSec + GeoIP)

Both block at the firewall, before a request reaches Traefik. Neither touches SSH, and GeoIP leaves Tailscale open worldwide.

- **CrowdSec** ([`docker/crowdsec`](docker/crowdsec/)) reads Traefik's access log, which has every public request with the real client IP ([`acquis.yaml`](docker/crowdsec/acquis.yaml)). It detects scans, brute force and known CVE probes, and adds the community blocklist. The host package `crowdsec-firewall-bouncer-iptables` enforces bans as the first rule in `INPUT` and `DOCKER-USER`. An allowlist holds the home IP and the Tailscale range, so we can't ban ourselves. The dashboard is [CrowdSec Web UI](https://github.com/TheDuffman85/crowdsec-web-ui).
  - **Ban length:** 4 h for a first ban, then 4 h more for each earlier ban. Addresses of my phone's mobile network get 10 minutes, because they are shared and change often ([`profiles.yaml`](docker/crowdsec/config/profiles.yaml)).
  - **Failed logins at the home apps** lead to a ban after 5 wrong passwords at any pace ([`homelab/gateway-login-fail`](docker/crowdsec/config/scenarios/homelab-gateway-login-fail.yaml)). It counts only when the app itself answers `401` to a login, not the gateway's own `401`. Nextcloud is left to its own brute-force protection.
  - **Exception for my own signed-in apps:** SparkyFitness sends over 60 requests when a workout opens, which the crawler rule took for a scan. [This parser](docker/crowdsec/config/parsers/s02-enrich/homelab-own-apps.yaml) skips requests that passed the client certificate or Pocket ID, signed-in Nextcloud syncing, and API calls from a page whose login has expired. It names the apps by their Pangolin resource, so add a new or renamed app there.
  - **Unban:** `docker exec crowdsec cscli decisions delete --ip <ip>`.
- **GeoIP** ([`host/geoip-allow.sh`](host/geoip-allow.sh) with its systemd units) lets ports 80/443 accept only German and Kuwaiti networks (ipdeny.com) and Google's own service networks, which Google Home needs to reach Home Assistant.
  - Anyone can send requests from Google's networks, so the script also writes a Traefik router that answers them `403` everywhere except on Home Assistant's two Google paths.
  - The script refuses a short or empty list, so a failed download can't block everyone. `geoip-allow.sh off` removes the rule.
  - Certificates use DNS-01, so Let's Encrypt never needs port 80.

## Gateway: Pangolin + Pocket ID

[Pangolin](https://github.com/fosrl/pangolin) (Community Edition) is Traefik plus a dashboard that decides who may open which app. [Pocket ID](https://pocket-id.org) is the login: one account per person, with a passkey.

- **[`docker/pangolin`](docker/pangolin/)** runs `pangolin` (dashboard, API, rules) and `traefik` (443, while 80 only redirects to HTTPS). Traefik joins `proxy-net` and reaches apps by container name.
  - `config/config.yml` holds Pangolin's `server.secret`, which can't come from `.env`, so keep it at mode 600, like `config/db/db.sqlite`.
  - The image is pinned. Update it on purpose, together with the Badger plugin version, as its update guide describes.
  - `traefik.config_token` makes sure no other container can read Traefik's routes from Pangolin.
- **API without the dashboard:** `enable_integration_api: true` starts Pangolin's REST API on port 3003, reachable only inside Docker. Scripts use a root API key from a root-only file. The reference is the `config/openapi.yaml` that Pangolin writes at start.
- **Secrets:** every stack keeps passwords and keys in its own git-ignored `.env`. `.env.example` shows the names.
- **No tunnels.** Pangolin's own tunnel parts (Gerbil, Newt) are not installed. Home is reached over Tailscale, and Pangolin's VPN uses the same `100.64.0.0/10` range, which clashes on Linux. The `gerbil:` block in `config.yml` only satisfies Pangolin's config check.
- **Certificate.** Traefik gets `*.yourdomain.dedyn.io` from Let's Encrypt by DNS-01 through deSEC. The deSEC token may only write the two `_acme-challenge` TXT records and only works from the VM's IP.
- **Compression and TCP.** A `compress` middleware sends text replies as zstd, Brotli or gzip. Traefik's compose sets two TCP options under `sysctls:`, because a container doesn't take them from the host.
- **[`docker/pocket-id`](docker/pocket-id/)** has no published port. Traefik routes it from [`dynamic_config.yml`](docker/pangolin/config/traefik/dynamic_config.yml), not as a Pangolin resource, so the login never depends on the gate it feeds. It runs as user `65532`, which must own `data/`. Back up its `ENCRYPTION_KEY`: without it Pocket ID can't read its data. Traefik carries a Docker network alias with Pocket ID's name, so Pangolin reaches it directly inside Docker.
- **Pocket ID → Pangolin.** In Pocket ID, create an OIDC client with the callback `https://oracle-pangolin.yourdomain.dedyn.io/auth/idp/*/oidc/callback` and access *All Users* (the default, "selected groups" with no group, denies everyone). In Pangolin, add it as an identity provider with identifier `preferred_username` and auto-provisioning. The role rule `preferred_username == '<you>' && 'Admin' || 'Member'` makes you Admin and everyone else Member. A Member sees only the apps given to that role.
- **Login lifetime:** a Pangolin session lasts 30 days and extends while used. Pocket ID's own sign-in lasts about an hour.

### Admin links: Tailscale = app login, internet = Pocket ID first

`oracle-pangolin`, `oracle-pocketid`, `oracle-uptimekuma`, `oracle-crowdsec` and `oracle-backrest` under `yourdomain.dedyn.io` all use the wildcard certificate.

- **Trusted = Tailscale or home.** From `100.64.0.0/10` or home's internet IP, the apps open straight to their own login. [`host/home-ip-trust.py`](host/home-ip-trust.py) keeps the home IP current.
- **Admin-only:** Kuma, CrowdSec Web UI and Backrest answer `403` from anywhere else. Pocket ID's admin pages and admin API are locked the same way.
- **From the internet:** first the host firewall, then the Pocket ID passkey, then the app's own login. Of Pangolin's dashboard, the internet reaches only the parts that this login needs. The rest answers only over Tailscale or from home. Sign-ups are closed in both apps.
- **Trusted from anywhere on Tailscale:** the VM advertises its own public IP as a Tailscale route and holds that IP on `lo` ([`host/public-ip-loopback.service`](host/public-ip-loopback.service)). A device with Tailscale on then arrives with its `100.x` address and counts as trusted, with normal public DNS.
- **Direct Tailscale ports** are only for machines: `<TAILSCALE-IP>:3001` (Kuma, for the pushes), `:2376` (Hawser, for home's Dockhand) and `:27973` (glance-agent).

### Home apps through the gateway

```
 phone / friend (no Tailscale) ─► public DNS: *.yourdomain.dedyn.io → VM
   ─► GeoIP + CrowdSec ─► Traefik ─► Pocket ID ─► Pangolin resource
   ─► Tailscale (ACL: TCP 443 to the home server only) ─► home NPM ─► app
```

Home apps are published one by one. Everything else stays reachable only at home or over Tailscale. All are **Admin role only** except BentoPDF, which Members may open too. Pangolin rules decide which paths skip Pocket ID, so sync apps and outside services work. Password logins never skip it.

| App | Paths that skip Pocket ID | Behind Pocket ID |
|---|---|---|
| BentoPDF, Floppy, Sure, Wardrowbe, Dynacat | none | everything. Wardrowbe and Dynacat have no login of their own, so Pocket ID is their only lock |
| SparkyFitness | `/api/auth/settings`, `/api/auth/get-session` (the login page) | everything else |
| Immich | `/.well-known/immich` | everything else |
| Nextcloud | `/remote.php/*`, `/ocs/*`, `/status.php`, `/index.php/login/v2`, `/index.php/login/v2/poll`, `/login/v2`, `/login/v2/poll`, `/.well-known/*`, `/index.php/core/preview*`, `/index.php/avatar/*`, `/index.php/apps/*/api/*` (and the same without `index.php`) | the web UI and `/login` |
| Home Assistant (for Google Home and Gemini) | `/api/google_assistant`, `/auth/token` | everything else, including the login page and `/auth/authorize` |
| Phone apps: `ha-app`, `immich-app`, `sparky-app` | everything, but the phone must show a client certificate (mTLS) | nothing |

**Not published:** Dockhand (it holds the Docker socket), NPM admin, Backrest, Kuma, AdGuard, the Nextcloud AIO admin, Immich Drop and Navidrome. Every Subsonic request to Navidrome carries the account password or a hash of it.

**Nextcloud** has `token_auth_enforced = true`, so apps must use app passwords and the account password works only in the web login, behind Pocket ID. A new device logs in through the browser, which shows Pocket ID first. `trusted_proxies` also lists the VM's Tailscale IP, so its brute-force protection sees each visitor's real address.

#### Phone apps with a client certificate

Pangolin has no "certificate or login" mode on one address, so each phone app gets a second name. Browsers keep the normal names with Pocket ID. One private CA covers all of them, and one certificate per person opens every `-app` address.

- **On the phone:** the Home Assistant app picks the certificate from Android (installed as a *VPN and app user certificate*). SparkyFitness imports the `.p12` file under *Advanced options*, Immich under *Settings → Advanced*, only while signed out.
- **Add an app:** in Pangolin, create a resource `<name>-app` with the same target, *TLS server name* and *Host header* as the normal one, upload the CA and turn mTLS on. Turn Pocket ID off last, after a test without the certificate is refused. Add a self-rewrite for the new name in home AdGuard.
- **Lost phone:** Pangolin trusts the CA and can't block a single certificate. The only way is to replace the CA and every certificate.
- **Nextcloud has no `-app` name,** because AIO sets `overwritehost` and sends every client back to its normal name.

#### How a published app is wired

1. **DNS (deSEC).** `*` is an A record to the VM's public IP. The apex keeps the home IP (DDNS), and the phone's DoT name is a CNAME to the apex, so DNS-over-TLS goes home. No per-app records.
2. **Pangolin resource.** Same name as at home, target `https://<HOME-TAILSCALE-IP>:443`, with *TLS server name* and *Host header* set to the app's name so home NPM picks the right host. Rule: from `100.64.0.0/10` → bypass. Skip to identity provider Pocket ID. Who may open it is set per resource.
3. **Home NPM.** [`http_top.conf`](../docker/nginx-proxy-manager/data/nginx/custom/http_top.conf) answers the VM with `403` unless the host is listed, and [`server_proxy.conf`](../docker/nginx-proxy-manager/data/nginx/custom/server_proxy.conf) enforces it for every proxy host. A broken-into VM then reaches none of the unpublished apps. NPM must see the VM's real IP for this, which [`tailscale-docker-realip.service`](../docker/scripts/tailscale-docker-realip.service) takes care of.
4. **Home AdGuard.** The phone asks home AdGuard everywhere, so without this step it would get the LAN address on mobile data too. Give the app a self-rewrite (it leaves the `*.yourdomain` wildcard rewrite), then one rule that gives the home server only to questions from home, LAN or Tailscale:

```
||app^$dnsrewrite=<HOME-LAN-IP>,client=192.168.0.0/16|172.16.0.0/12|10.0.0.0/8|100.64.0.0/10|fd7a:115c:a1e0::/48|fe80::/10|fc00::/7|<HOME-IPV6-/64>|127.0.0.1|::1
```

The Docker ranges are there because home containers also ask AdGuard. If home's IPv6 prefix changes, the phone at home takes the gateway until the rule is updated.

To unpublish an app, undo steps 2 to 4. After a change in `http_top.conf`, run `nginx -s reload` in the NPM container.

## Radio relay

Home Navidrome's HLS-only radios stream from `radio.yourdomain.dedyn.io`. On the internet that name goes to a `radio-relay` on the VM, built from the same code as at home ([`../docker/navidrome/radio-relay`](../docker/navidrome/radio-relay/)), so the radios also play in music apps away from home. It is public, with at most 3 streams per IP at once, because each listener starts an ffmpeg. [`docker/navidrome`](docker/navidrome/) also contains Navidrome and AudioMuse, but only `radio-relay` runs here.

## Uptime Kuma (watching home)

[`docker/uptime-kuma`](docker/uptime-kuma/) watches the home server from outside, so an alert still goes out when the home internet is down. These monitors watch home:

- **Home internet (DoT 853):** a TCP check of the home public DoT port every 60 s.
- **Home server heartbeat:** a push the home server sends every minute, but only while the home Kuma answers.
- **Home NPM blocks the VM:** opens an unpublished home app every 10 min, and only `403` counts as up. A `200` means home NPM no longer sees the VM's real IP (see [the home README](../README.md#how-it-fits-together)).

The others watch the VM itself: its containers, and the jobs in the schedule below through push monitors. Push monitors for daily or weekly jobs have no retries, so one failed run alerts. In the other direction, the home Kuma watches the gateway and Pocket ID.

## AFK corner

[`docker/afk`](docker/afk/) is an Android container for Roblox and a small web desktop to watch and control it.

- **`afk-android`** ([redroid](https://github.com/remote-android/redroid-doc), Android 13, 64-bit only as A1 requires): 640×360 at 15 fps with software rendering and a 5 GB memory limit. It needs `privileged: true`, has no published port, and has `restart: "no"`, so it's started and stopped by hand.
- **`afk-desktop`** ([webtop](https://docs.linuxserver.io/images/docker-webtop/), Debian XFCE): a browser plus scrcpy showing the Android screen. It has no login of its own, so its name is a plain Traefik router with `tailscale-only`.
- **`afk-clicker`** ([`clicker.sh`](docker/afk/clicker.sh)): while the Android window is closed, a tiny swipe every 5 s keeps Roblox from kicking the player for being idle.
- **Own network:** the desktop runs a full browser, so it isn't on `proxy-net` with the other apps. It joins `afk-web`, shared only with Traefik and Kuma.

## Dockhand (Hawser agent)

The home Dockhand manages this VM through [Hawser](docker/hawser/) in standard mode: home connects to `<TAILSCALE-IP>:2376` with a token, and the VM never connects to home.

- **Where the compose files live.** Dockhand reads them on the home server, in `/opt/docker/oracle/<app>/`. On *Save & redeploy*, Hawser writes the compose file to `/opt/docker/<app>/` on the VM and runs it there, so relative paths like `./conf` stay on the VM.
- **Keep both copies identical.** The first redeploy overwrites the VM's compose file with the home copy. If a stack needs an `.env`, the home copy needs it too.
- **Removing a stack** in Dockhand stops its containers and forgets it. The files stay.
- **Hawser itself stays untracked,** because redeploying the agent through itself would cut its own connection. Update it over SSH.

## Other containers

- **`glance-agent`** ([compose](docker/glance-agent/docker-compose.yml)): [Glance agent](https://github.com/glanceapp/agent) that gives the home Dynacat its "Oracle Server" widget. Tailscale only, and every request needs the `TOKEN` from `.env`. The empty `disk/` folder is mounted so the agent can report the boot volume.
- **`oracle-keepalive`** ([compose](docker/oracle-keepalive/docker-compose.yml), [script](docker/oracle-keepalive/keepalive.py)): a guard against Oracle's idle reclaim, which stops an Always Free VM when CPU, network and memory all stay under 20% for 7 days. It holds 2 GB of locked RAM and runs a light CPU burst every hour at the lowest priority. Remove it once real services keep the VM busy.
- **`adguardhome`** ([compose](docker/adguardhome/)) is **switched off**. It is a copy of the home AdGuard, meant as a second DNS server for the phone. To use it:
  1. Start it here, and start `docker compose --profile oracle-replica up -d` in the home AdGuard stack, which copies home's settings to it every hour.
  2. Schedule [`cert-reload.sh`](docker/adguardhome/cert-reload.sh) daily and open TCP 853 in the Oracle security list.
  3. Point the phone's DoT name at the VM. [`scripts/dns-failover.py`](../docker/scripts/dns-failover.py) on the home server can switch that name automatically.
  4. Keep `allowed_clients` limited to the phone's ClientID and private ranges, or it becomes an open resolver.

## Disk (btrfs, 50 GB)

- **Layout:** the same subvolumes as home without the swap one, all `compress=zstd:1,noatime`. `/boot` (ext4) and the EFI partition stay separate, so GRUB never reads btrfs. Snapper has the same limits as home.
- **Moving to a smaller or btrfs disk.** Oracle can make a boot volume bigger but not smaller. Use *Replace boot volume* with a fresh Ubuntu image at the new size (keeping the old volume), replace it back, and attach the new volume to the running VM as a second disk. With Docker stopped, run `mkfs.btrfs`, create the subvolumes, `rsync -aHAXx` `/` and `/boot`, write an fstab by UUID, and in a chroot run `update-initramfs`, `grub-install --no-nvram` and `update-grub`. Then replace the boot volume with the new one. The old volume stays as the undo.
- **Speed:** Oracle's *balanced* volumes get 60 IOPS and 480 KB/s per GB, so 50 GB gives about 3,000 IOPS and 24 MB/s.
- **Swap:** 4 GB of compressed swap in RAM (zram with zstd), no swap on disk.

## Scheduled jobs (Oracle VM)

All times Europe/Berlin. The slots match the home server ([schedule](../README.md#scheduled-jobs-home-server)). OS updates install themselves after the backup and upload, but the VM never reboots by itself: a Discord alert says when a reboot is due.

| When | Job | Runs from |
|---|---|---|
| 00:00 | Log rotation, including [Traefik's access log](host/logrotate-pangolin-traefik) (7 days) and the [cron jobs' logs](host/logrotate-cron-logs) | systemd |
| 01:00 | Dockhand update check, as on the home server | Dockhand, through its agent |
| Mon 01:00 | Docker cleanup: images and build cache unused for 7 days | user crontab |
| Mon 01:10 | GeoIP: refresh the country and Google lists, then re-apply the 80/443 rule | systemd `geoip-allow-update.timer` |
| 02:00 | apt: download package lists | systemd `apt-daily.timer` |
| 03:00 | Consistent copies of the SQLite databases (Pocket ID, Pangolin, Kuma, CrowdSec, CrowdSec Web UI) without stopping containers ([`host/oracle-db-snapshots.py`](host/oracle-db-snapshots.py)) | root crontab |
| 03:05 | Host config copy into `/opt/docker/host-config`, same script as home ([`host-config-backup.sh`](../docker/scripts/host-config-backup.sh)) | root crontab |
| 03:15 | Backrest: backup of `/opt/docker`, without snapshots, caches and Traefik's access logs. Keeps 7 daily, 4 weekly, 6 monthly. Prune and check on the 1st at 00:00 ([`docker/backrest`](docker/backrest/)) | Backrest |
| 04:00 | Upload of the Backrest repository to Google Drive, only if tonight's database copies and backup exist ([`host/oracle-gdrive-upload.sh`](host/oracle-gdrive-upload.sh)). Use your own Google client ID for rclone, with the `drive.file` scope, so it sees only its own files | root crontab |
| 04:15 | Unattended upgrades: all Ubuntu updates, the Docker engine and the CrowdSec bouncer. A Docker update restarts every container | systemd `apt-daily-upgrade.timer` |
| 05:00, and 90 s after boot | Reboot check → Kuma "Oracle reboot needed" ([`host/reboot-needed.sh`](host/reboot-needed.sh)) | user crontab |
| Mon 05:15 | radio-relay: weekly test, monthly rebuild with rollback, as on the home server ([`radio-relay-rebuild.sh`](../docker/navidrome/radio-relay-rebuild.sh)) | user crontab |
| 07:20 | Disk space of `/` → Kuma "Oracle disk space", down at 85% used | user crontab |
| Hourly at :25 | Idle limit → Kuma "Oracle idle limit", down when memory in use is under 22% or `oracle-keepalive` is not running (Oracle can reclaim an idle VM, see `oracle-keepalive`) | user crontab |
| Every 5 min | Home IP trust: when home's internet IP changes, swaps it in Traefik's rules, Pangolin's rules and CrowdSec's allowlist ([`host/home-ip-trust.py`](host/home-ip-trust.py)) | root crontab |
| Hourly | Snapper snapshots of `/` and `/opt/docker` | systemd |
| Weekly | SSD trim | systemd `fstrim.timer` |

## Host configuration

`/etc/ssh/sshd_config.d/10-hardening.conf`
```
# Homelab hardening: key-only login for ubuntu, no root, no X11
PermitRootLogin no
PasswordAuthentication no
KbdInteractiveAuthentication no
X11Forwarding no
AllowUsers ubuntu
```

`/etc/sysctl.d/90-bbr.conf` (plus `tcp_bbr` in `/etc/modules-load.d/bbr.conf`). BBR is much faster than CUBIC on lossy connections such as mobile data (230–250 Mbit/s against 7 with 1 % loss), but about 10 % slower on a clean path. Containers pick it up when they start.
```
net.ipv4.tcp_congestion_control = bbr
```

`/etc/sysctl.d/90-tcp-tuning.conf`, the same as home
```
# Keep the TCP send speed after idle pauses
net.ipv4.tcp_slow_start_after_idle = 0
# Queue less unsent data per socket, so HTTP/2 can send urgent parts first
net.ipv4.tcp_notsent_lowat = 16384
```

`/etc/systemd/zram-generator.conf`
```
# Homelab: 4 GB compressed swap in RAM (zstd). Oracle has no disk swap; a memory spike swaps here instead of killing a container.
[zram0]
zram-size = 4096
compression-algorithm = zstd
swap-priority = 100
```

`/etc/apt/apt.conf.d/52homelab-unattended`
```
// Homelab: also install normal Ubuntu updates automatically (not only security),
// remove unused kernels/deps. Never reboot by itself: /opt/docker/reboot-needed.sh tells Uptime Kuma (Discord) when a reboot is due.
Unattended-Upgrade::Allowed-Origins {
        "${distro_id}:${distro_codename}-updates";
        "Docker:${distro_codename}";      // Docker engine from download.docker.com (restarts all containers)
        "packagecloud.io/crowdsec/crowdsec:${distro_codename}";   // CrowdSec firewall bouncer (iptables blocking on the host)
};
Unattended-Upgrade::Remove-Unused-Kernel-Packages "true";
Unattended-Upgrade::Remove-Unused-Dependencies "true";
Unattended-Upgrade::Automatic-Reboot "false";
```

`/etc/systemd/system/apt-daily.timer.d/override.conf` (and the same for `apt-daily-upgrade.timer` with `04:15`)
```
[Timer]
# Homelab: fixed nightly schedule
OnCalendar=
OnCalendar=*-*-* 02:00
RandomizedDelaySec=0
```

`/etc/systemd/journald.conf.d/size.conf`
```
[Journal]
# Homelab: keep system logs small
SystemMaxUse=200M
```

`/etc/sysctl.d/60-tailscale-bind.conf`: lets Docker bind admin UIs to the Tailscale IP even if Docker starts before Tailscale at boot.
```
net.ipv4.ip_nonlocal_bind = 1
```

`/etc/docker/daemon.json`
```json
{
  "log-driver": "local",
  "log-opts": { "max-size": "2m", "max-file": "2" },
  "no-new-privileges": true
}
```
No `live-restore`, the same as home: with it, Hawser keeps a dead Docker socket after a Docker update.

`/etc/iptables/rules.v4`: changes to Oracle's image defaults
```diff
-A INPUT -p tcp -m state --state NEW -m tcp --dport 22 -j ACCEPT
+A INPUT -i tailscale0 -p tcp -m state --state NEW -m tcp --dport 22 -j ACCEPT
+A INPUT -p udp -m udp --dport 41641 -j ACCEPT
-A FORWARD -j REJECT --reject-with icmp-host-prohibited   # breaks Docker published ports
```

Crontab of `ubuntu`
```
# Weekly Docker cleanup (docker-cleanup), Monday 01:00 like Dockhand prune at home: images and build cache unused for 7 days
0 1 * * 1 docker image prune -af --filter until=168h >/dev/null && docker builder prune -af --filter until=168h >/dev/null
# radio-relay: weekly test, rebuild with rollback on the first Monday of the month (navidrome/radio-relay-rebuild.sh)
15 5 * * 1 /opt/docker/navidrome/radio-relay-rebuild.sh "http://<TAILSCALE-IP>:3001/api/push/<TOKEN>" >> /opt/docker/navidrome/radio-relay-rebuild.log 2>&1
0 5 * * * /opt/docker/reboot-needed.sh "http://<TAILSCALE-IP>:3001/api/push/<TOKEN>" >/dev/null 2>&1
@reboot sleep 90 && /opt/docker/reboot-needed.sh "http://<TAILSCALE-IP>:3001/api/push/<TOKEN>" >/dev/null 2>&1
# Disk space of / -> Kuma "Oracle disk space" (down at 85% used, like home's disk-health.sh)
20 7 * * * u=$(df --output=pcent / | tail -1 | tr -dc 0-9); s=up; [ "$u" -ge 85 ] && s=down; curl -fsS -m 10 -G -o /dev/null "http://<TAILSCALE-IP>:3001/api/push/<TOKEN>" --data-urlencode "status=$s" --data-urlencode "msg=/ is $u percent used"
# Oracle idle limit -> Kuma "Oracle idle limit": down when memory in use is under 22 percent (Oracle reclaims at 20) or oracle-keepalive is not running
25 * * * * m=$(awk '/^MemTotal/{t=$2}/^MemAvailable/{a=$2}END{print int((t-a)*100/t)}' /proc/meminfo); k=$(docker inspect -f '{{.State.Running}}' oracle-keepalive 2>/dev/null); s=up; { [ "$m" -ge 22 ] && [ "$k" = true ]; } || s=down; curl -fsS -m 10 -G -o /dev/null "http://<TAILSCALE-IP>:3001/api/push/<TOKEN>" --data-urlencode "status=$s" --data-urlencode "msg=memory $m percent used (limit 20), keepalive running: ${k:-no}"
```

Crontab of `root`
```
# Oracle apps' SQLite databases -> consistent .snapshot copies before Backrest (03:15)
0 3 * * * /usr/local/sbin/oracle-db-snapshots.py >> /var/log/cron-logs/oracle-db-snapshots.log 2>&1
# Host config (/etc, crontabs, /usr/local, public ssh keys, package lists) -> /opt/docker/host-config before the 03:15 backup
5 3 * * * /usr/local/sbin/host-config-backup.sh "http://<TAILSCALE-IP>:3001/api/push/<TOKEN>" >> /var/log/cron-logs/host-config-backup.log 2>&1
# Backrest repo -> Google Drive, only if tonight's DB copies (6) and Backrest snapshot exist
0 4 * * * /usr/local/sbin/oracle-gdrive-upload.sh "http://<TAILSCALE-IP>:3001/api/push/<TOKEN>"
*/5 * * * * /usr/local/sbin/home-ip-trust.py >> /var/log/cron-logs/home-ip-trust.log 2>&1
```

`/etc/cloud/cloud.cfg.d/99-homelab-hostname.cfg`: hostname `oracle-homelab` (same as its Tailscale name and the Oracle instance name), kept across reboots
```yaml
# Homelab: keep our own hostname (cloud-init would reset it to the Oracle name on boot)
preserve_hostname: true
hostname: oracle-homelab
fqdn: oracle-homelab
```

Also: `rpcbind` disabled and masked, timezone Europe/Berlin, `tailscale set --auto-update=true`, and `tailscale set --snat-subnet-routes=false`. Without that last one, Tailscale can rewrite the source address of its connections to Docker's gateway, and every "Tailscale only" rule answers 403.

## Connecting

Tailscale on, then `ssh ubuntu@<TAILSCALE-IP>` with that device's own key. The public IP has no SSH.
