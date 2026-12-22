# Oracle Cloud VM (Always Free)

A second, public-facing server next to the home server: an Oracle Cloud **Always Free** ARM VM (2 OCPU, 12 GB RAM, 50 GB btrfs boot disk, Ubuntu 24.04 aarch64). It hosts what has to stay up or face the internet (the public Pangolin gateway with Pocket ID login, which also publishes chosen home apps; Uptime Kuma watching home) while the home server keeps the data. Compose files live under [`docker/`](docker/), which mirrors `/opt/docker/` on the VM.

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

Port 853 (DoT) was removed from the security list on 2026-10-29 while the VM's AdGuard is off; add it back when AdGuard returns.

- **Cost guards (Oracle account):** quota policy `free-tier-only` caps everything at Always Free amounts (A1 2 OCPU / 12 GB, block storage 200 GB in the VM's AD and 0 in the others, no reserved public IPs, no paid services) and a budget `zero-cost-guard` (EUR 1, alerts at 1 % actual and forecast). Oracle halved the free A1 allowance on 2026-06-15 to 2 OCPU / 12 GB; the console's banner still shows the old 4 / 24.
- **Least privilege:** the CLI runs as an API-key-only user `cli-bot` (group `homelab-ops`) that may manage only the `homelab` compartment and read costs. The admin account uses MFA and is kept out of day-to-day work.
- **SSH:** key only, user `ubuntu`, no root, no X11, reachable over Tailscale only. One key per device.

## AdGuard Home (stopped)

**Switched off on 2026-10-27; the files stay for later.** The home AdGuard is the only DNS: the phone's DoT name is a CNAME to the home apex, the VM's container is down (`docker compose down`), the home `adguardhome-sync` sits behind the compose profile `oracle-replica`, and the 02:30 cert reload below is commented out. The home server's old failover script (`scripts/dns-failover.py`) is replaced by a gateway heartbeat. To bring it back: `docker compose up -d` here, `docker compose --profile oracle-replica up -d` in the home AdGuard stack, re-enable the cron line, add TCP 853 back to the Oracle security list, and point the phone's name at the VM again. The notes below describe it as it ran.

[`docker/adguardhome`](docker/adguardhome/) is a copy of the home server's AdGuard, so the phone can use either one with the same Private DNS name. The config was copied from home with three changes: web UI on port 80 inside the container, HTTPS UI off and DNS-over-QUIC off (Oracle only lets TCP 853 in).

- **Bridge network, not host.** Only the published ports exist: DoT `853` public; plain DNS `53` and the web UI `8880` on the Tailscale IP only.
- **Not an open resolver.** `allowed_clients` accepts only the phone's ClientID (the first label of the DoT hostname) plus private and Tailscale ranges, which cannot arrive from the internet. Tested from outside: the phone's ClientID resolves and blocks ads, while no ClientID or a wrong one gets `REFUSED`.
- **Certificate.** The `cert-sync` sidecar ([traefik-certs-dumper](https://github.com/ldez/traefik-certs-dumper)) exports the wildcard cert from Traefik's `acme.json` as PEM every hour, read-only and through memory only. AdGuard picks up new files by itself; `cert-reload.sh` at 02:30 restarts it if the served cert still differs.
- **Real client IPs.** `trusted_proxies` includes `proxy-net` (`172.18.0.0/16`), so logins through the link are counted per device, not all as Traefik's IP. A lockout then only hits the device that failed. The sync can't overwrite this setting: it is not part of AdGuard's API.
- **Settings follow home.** The `adguardhome-sync` service in the home [AdGuard stack](../docker/adguardhome/) copies home's settings to this AdGuard every hour, except TLS and DHCP. Change settings at home only.
- **Phone failover.** The phone's DoT name (`<ClientID>.yourdomain.dedyn.io`) has its own A record pointing to this VM, with a 60 s TTL. It is set through deSEC's DynDNS interface, because normal records need at least 900 s. Every minute [`scripts/dns-failover.py`](../docker/scripts/dns-failover.py) on the home server checks this AdGuard over DoT with the phone's ClientID and reports to Uptime Kuma. After 3 failures it deletes that record, so the wildcard CNAME sends the phone home. After 10 good checks in a row it points the record back to the VM (tested both ways; by hand: `dns-failover.py --to-vm`). It never switches while home has no internet or the home AdGuard is down. The check verifies the certificate, so an expired or wrong cert also alerts.

## Public web protection (CrowdSec + GeoIP)

Both block at the firewall, before a request reaches Traefik. Neither touches SSH (Tailscale only), and GeoIP leaves Tailscale open worldwide.

- **CrowdSec** ([`docker/crowdsec`](docker/crowdsec/)) reads Traefik's access log, which has every public request with the real client IP ([`acquis.yaml`](docker/crowdsec/acquis.yaml), collection `crowdsecurity/traefik`; [`host/logrotate-pangolin-traefik`](host/logrotate-pangolin-traefik) keeps 7 days). Pangolin has no CrowdSec of its own, so this stays. Its dashboard is [CrowdSec Web UI](https://github.com/TheDuffman85/crowdsec-web-ui) in the same compose: alerts, bans and metrics, its own login, no Docker socket. It logs in to CrowdSec as the machine `crowdsec-web-ui` and is Tailscale-only: `oracle-crowdsec` (Pangolin rules: Tailscale → bypass, everything else blocked) or `<TAILSCALE-IP>:3002`. It detects scans, brute force and known CVE probes, and adds the community blocklist. The host package `crowdsec-firewall-bouncer-iptables` (CrowdSec's apt repository) enforces bans as the first rule in `INPUT` and `DOCKER-USER`. An allowlist `homelab` holds the home public IP and `100.64.0.0/10`, so we can't ban ourselves.
- **GeoIP** ([`host/geoip-allow.sh`](host/geoip-allow.sh) with its systemd units) is an `ipset` of German and Kuwaiti networks from ipdeny.com, plus Google's own service networks (`goog.json` minus the Google Cloud customer ranges in `cloud.json`, since 2026-12-13): Google Home's servers call Home Assistant's `/auth/token` and `/api/google_assistant` from the US, and were dropped here before Traefik could log them. In `DOCKER-USER`, ports 80/443 on the public interface accept only those. Certificates use DNS-01, so Let's Encrypt never needs port 80. The script refuses to apply a short or empty list, so a failed download can't block everyone. `geoip-allow.sh off` removes the rule. Anyone can send requests from Google's networks (Apps Script `UrlFetchApp`), so since 2026-12-15 `apply` also writes a Traefik router (`google-only-ha`, between BEGIN/END markers in `dynamic_config.yml`, rewritten only when the list changes) that answers those networks `403` everywhere except Home Assistant's two Google paths.

## Gateway: Pangolin + Pocket ID

[Pangolin](https://github.com/fosrl/pangolin) (Community Edition) replaced Nginx Proxy Manager on 2026-10-27. It is Traefik plus a dashboard that decides who may open which app. [Pocket ID](https://pocket-id.org) is the login: one account per person, with a passkey.

- **[`docker/pangolin`](docker/pangolin/)**: `pangolin` (dashboard, API, rules) and `traefik` (ports 80/443; 80 only redirects to HTTPS). Traefik joins `proxy-net` and reaches apps by container name. The compose also creates `afk-web`, a network only Traefik, the AFK desktop and Kuma join (see *AFK corner*). `config/config.yml` holds Pangolin's `server.secret` (it can't come from `.env`), so it is mode 600, like its database `config/db/db.sqlite` (users, sessions, the encrypted OIDC secret); Pangolin runs as root inside its container and still reads both. Pangolin's image is pinned (bump it on purpose, with the Badger plugin version, as its update guide does). Pangolin hands Traefik its routes only with `traefik.config_token` from `config.yml`, which Traefik sends as a Bearer header (`traefik_config.yml`), so no other container on its network can read them (2026-12-15).
- **API without the dashboard:** `enable_integration_api: true` in `config.yml` starts Pangolin's REST API on port 3003, reachable only inside Docker (no Traefik route). A root API key (Server Admin → API Keys) in a root-only file on the VM lets scripts manage resources, rules and roles; the full reference is the `config/openapi.yaml` Pangolin writes at start.
- **Secrets:** every stack here keeps passwords and keys in its own `.env` (600, git-ignored; `.env.example` shows the names) and the compose files only reference `${VAR}`. Moved on 2026-10-29 with the resolved `docker compose config` checked identical before and after, so no container changed.
- **No tunnels.** Pangolin's own tunnel parts (Gerbil, Newt) are not installed. Home is reached over Tailscale, and Pangolin's VPN uses the same `100.64.0.0/10` range as Tailscale, which clashes on Linux. The `gerbil:` block in `config.yml` only satisfies Pangolin's config check.
- **Certificate.** Traefik gets `*.yourdomain.dedyn.io` from Let's Encrypt by DNS-01 through deSEC (token in `.env`) and renews it about 30 days before expiry. The deSEC token `oracle-traefik-acme` may only write the TXT records `_acme-challenge` and `_acme-challenge.oracle-pangolin` (the dashboard has its own cert), may not create or delete domains, and only works from the VM's public IP; everything else is read-only (tested: other records `403`, other IPs `401`). `LEGO_DISABLE_CNAME_SUPPORT=true` stays set: it was needed while the wildcard was a CNAME, which would have sent the `_acme-challenge` record to the apex. Pangolin rewrites `traefik_config.yml` when it updates (it drops the comments and sets the Badger plugin version itself, `v1.8.0` since 4 Nov). The keys added here survive that.
- **Compression and TCP.** A `compress` middleware on the HTTPS entry point sends text replies (HTML, CSS, JS, JSON, XML, SVG) as zstd, Brotli or gzip, and leaves music, video, pictures and anything an app already compressed alone. Pocket ID's login page went from 5.9 KB to 1.4 KB. Traefik's compose sets `tcp_slow_start_after_idle = 0` and `tcp_notsent_lowat = 16384` under `sysctls:`, because a container doesn't take them from the host (BBR it does).
- **[`docker/pocket-id`](docker/pocket-id/)**: no published port. Traefik routes it from [`dynamic_config.yml`](docker/pangolin/config/traefik/dynamic_config.yml), not as a Pangolin resource, so the login never depends on the gate it feeds. Pinned to `v3` (upgraded from v2 on 2026-12-11), so a new major version never arrives through `latest`. v3 runs as user `65532`, so `data/` belongs to that user, and keeps its settings and sign-in sessions in `francis.db` next to `pocket-id.db`. Back up its `ENCRYPTION_KEY`: without it Pocket ID can't read its data. Traefik carries a Docker network alias with Pocket ID's name, so Pangolin reaches Pocket ID directly inside Docker when it checks a login, whatever public DNS says.
- **Pocket ID → Pangolin.** OIDC client "Pangolin" (callback `https://oracle-pangolin.yourdomain.dedyn.io/auth/idp/*/oidc/callback`, access *All Users*; the default "selected groups" with no group denies everyone). In Pangolin, identity provider "Pocket ID" with identifier `preferred_username` and auto-provisioning: your own username becomes Admin, everyone else Member (`preferred_username == '<you>' && 'Admin' || 'Member'`). A Member sees only the apps given to the Member role.

### Admin links: Tailscale = app login, internet = Pocket ID first

`oracle-pangolin`, `oracle-pocketid`, `oracle-uptimekuma`, `oracle-crowdsec` and `oracle-backrest` under `yourdomain.dedyn.io` all use the wildcard certificate. Public DNS sends them to the VM through the wildcard record, at home too (home AdGuard only exempts them from its `*.yourdomain` rewrite).

- **Trusted = Tailscale or home:** Tailscale proves who you are, and so does home's internet IP (`<HOME-IP>/32`, kept current by [`host/home-ip-trust.py`](host/home-ip-trust.py)). From either, the apps open straight to their own login. Each is a Pangolin resource (site type *Local*, targets by container name) with the rules: from `100.64.0.0/10`, then from `<HOME-IP>/32` → bypass the gateway login.
- **Admin-only (trusted only):** Kuma, CrowdSec Web UI and Backrest add a last rule, `DROP /*`, so from anywhere else they get no login page at all; a Traefik router in front (`!ClientIP(100.64.0.0/10) && !ClientIP(<HOME-IP>/32)`) shows the styled `403` page instead of Pangolin's plain `401`. Pocket ID's admin pages and admin API are locked the same way (router `pocket-id-admin-public`).
- **From the internet:** first the host firewall (GeoIP DE/KW, CrowdSec), then the Pocket ID passkey (*skip to identity provider*: no Pangolin login page in between), then the app's own login. Pocket ID is public so this login can happen. Of Pangolin's dashboard, the internet reaches only the resource login (`/auth/resource/`, the Pocket ID callback `/auth/idp/`, page files `/_next/`, `favicon.ico`). Everything else, including the dashboard's own login page (where cancelling Pocket ID would otherwise land) and its email + password login (the server admin account, kept as a break-glass login), answers only over Tailscale (`ipAllowList`, internet: `403`). Sign-ups are closed in both apps. The home gateway check fetches `favicon.ico` for that reason. Blocked dashboard pages and names without a resource get styled pages (`error-pages` in the Pangolin compose, the same image as home NPM's) instead of Traefik's plain `403` / `404` text.
- **Radio relay:** home Navidrome's HLS-only radios (Kuwait FM) stream from `radio.yourdomain.dedyn.io`. On the internet that name goes to the VM's own `radio-relay` (same code as home, [`../docker/navidrome/radio-relay`](../docker/navidrome/radio-relay/)), so the radios also play in music apps away from home; home devices reach the home relay through home NPM. Public (GeoIP + CrowdSec apply), at most 3 streams per IP at once (`inFlightReq`), because each listener starts an ffmpeg. A listener that disappears without closing is dropped after 30 s, so no ffmpeg is left running.
- **Ban length:** 4 h for a first ban, then 4 h more for each ban the IP already had (8 h, 12 h, …), set by `duration_expr` in [`profiles.yaml`](docker/crowdsec/config/profiles.yaml). Exception, a **6-month ban** (4380 h, changed from 10 years on 2026-10-29: mobile carriers reuse IPs), for failed logins at the home apps behind the gateway, where only one person logs in (profile `homelab_login_6months`, first in the file):
  - [`homelab/gateway-login-fail`](docker/crowdsec/config/scenarios/homelab-gateway-login-fail.yaml): 5 wrong passwords at any pace (one leaks away every 30 days), counted from Traefik's log when the **app itself** answered `401` to a login: Immich `POST /api/auth/login`, SparkyFitness `POST /api/auth/sign-in/email`, Navidrome-style web `POST /auth/login`. Other `401`s (expired tokens, WebDAV clients connecting before they send the password) and the gateway's own `401` ("log in with Pocket ID first", server URL `-`) never count. Nextcloud is left to its own brute-force protection (real client IPs via `trusted_proxies`). Since 2026-12-13 the Immich and SparkyFitness password logins only reach the app after the Pocket ID login (see below), so this mostly matters for the web login. Paths are compared in lowercase, because the apps accept `/api/auth/Login` too. Since 2026-12-15 Immich and SparkyFitness have no `/api/*` bypass any more (see below), so a password login from the internet comes only after Pocket ID or with the phone's client certificate. Wrong passwords typed in the phone apps count here too.
  - Tested 2026-10-29 (with the 10-year length then): 5 slow wrong Immich logins → ban; 5 Pocket-ID-gate `401`s → nothing. Home's IP and Tailscale stay allowlisted. CrowdSec keeps counts in memory, so a restart starts them at 0. Unban: `docker exec crowdsec cscli decisions delete --ip <ip>`.
- **SparkyFitness exception** ([`homelab/sparkyfitness-plan`](docker/crowdsec/config/parsers/s02-enrich/homelab-sparkyfitness-plan.yaml), 2026-12-22): the app loads its workout plan with one request per day, 14 or more at once, and the crawler rule banned the phone's mobile IP for it three times. Answered (`200`) plan requests no longer count; refused ones and every other path still do.
- **Login lifetime:** a Pangolin session lasts 30 days and extends while used; Pocket ID's own sign-in lasts about an hour (default).
- **Trusted from anywhere on Tailscale:** the VM advertises its own public IP as a Tailscale route (`<PUBLIC-IP>/32`, approved in the admin console, allowed in the ACL) and holds that IP on `lo` ([`host/public-ip-loopback.service`](host/public-ip-loopback.service)). A device with Tailscale on then reaches the public address through Tailscale, arrives with its `100.x` address and counts as trusted, at home or away, with normal public DNS.
- **Direct Tailscale ports:** only for machines: `<TAILSCALE-IP>:3001` (Kuma: the home heartbeat and the backup push), `:2376` (Hawser, for home Dockhand), `:27973` (glance-agent). CrowdSec Web UI and Backrest have no published port; they open only through Pangolin.

### Home apps through the gateway

Home apps are published here one by one; everything not published stays reachable only at home or over Tailscale. Started 2026-10-28 with BentoPDF as the test app.

Published, all **Admin role only** except BentoPDF (also Member). Pangolin rules decide which paths skip Pocket ID, so sync apps and outside services work; password logins never skip it. The phone apps show a client certificate on their own `-app` names instead (below):

| App | Skip Pocket ID (`ACCEPT`) | Still need Pocket ID first (`PASS`, checked before the `ACCEPT`) |
|---|---|---|
| BentoPDF, Floppy, Sure, Wardrowbe, lastGLANCE, Dynacat | none | everything (Wardrowbe, lastGLANCE and Dynacat have no login of their own, since 2026-12-13; Pocket ID is their only lock, and Dynacat's editor can rewrite its config) |
| SparkyFitness (since 2026-12-13) | `/api/auth/settings`, `/api/auth/get-session` (the login page) | everything else; the phone app uses `sparky-app` |
| Immich (since 2026-12-13) | `/.well-known/immich` | everything else; the phone app uses `immich-app` |
| Nextcloud (since 2026-12-13) | `/remote.php/*`, `/ocs/*`, `/status.php`, `/index.php/login/v2`, `/index.php/login/v2/poll`, `/login/v2`, `/login/v2/poll`, `/.well-known/*`, `/index.php/core/preview*`, `/index.php/avatar/*`, `/index.php/apps/*/api/*` (and the same without `index.php`) | the web UI and `/login` |
| Home Assistant (since 2026-12-13, for Google Home and Gemini) | `/api/google_assistant` (Google's servers send smart-home requests here with an HA access token), `/auth/token` (Google swaps its link code for tokens) | everything else, including the HA login page and `/auth/authorize`, where the account link is made in your own browser |
| Phone apps: `ha-app` (since 2026-12-15), `immich-app` and `sparky-app` (since 2026-12-22) under `yourdomain.dedyn.io` | no Pocket ID: the phone must show a client certificate (mTLS), then the app's own login applies | requests without the certificate end in the TLS handshake |
| Navidrome, Immich Drop | resources exist but are **disabled** (NPM lines commented out) | |

**Phone apps** use a client certificate (mTLS) instead of Pocket ID. Pangolin has no "certificate or login" mode on one address, so each app has a second name: `ha-app`, `immich-app` and `sparky-app`. Browsers keep the normal names with Pocket ID. One private CA (10 years) covers all of them, and one certificate per person (5 years) opens every `-app` address, including ones added later. The CA's key is on the PC and in `/root/homelab-phone-ca` on the home server, not in any backup.

- **On the phone:** the Home Assistant app picks the certificate from Android (installed as a *VPN and app user certificate*). SparkyFitness imports the `.p12` file under *Advanced options*, Immich under *Settings → Advanced*, only while signed out.
- **Add an app:** in Pangolin, a resource `<name>-app` with the same target, *TLS server name* and *Host header* as the normal one, the CA uploaded and mTLS on. Turn Pocket ID off last, after a test without the certificate is refused. In home AdGuard, a self-rewrite for the new name. Nobody needs a new certificate.
- **At home:** AdGuard answers `ha-app` with the LAN address. `immich-app` and `sparky-app` go through the gateway at home too; Immich's *automatic URL switching* can use `immich` directly on the home Wi-Fi.
- **Lost phone:** Pangolin trusts the CA and can't block a single certificate. Replacing the CA and every certificate is the only way.
- **Nextcloud has no `-app` name:** AIO sets `overwritehost`, so Nextcloud sends every client back to its normal name. Its apps use app passwords.

Why this is safe with simple app passwords:
- **SparkyFitness:** a password login needs Pocket ID first (web) or the certificate (phone app).
- **Immich:** the same. The phone app stays signed in, so it needs the password only for a first login or after signing out.
- **Nextcloud:** `token_auth_enforced = true` makes apps use app passwords; the account password works only in the web login, behind Pocket ID. The Android app and lastGLANCE already used app passwords. A new device logs in through the browser (login flow v2), which shows the Pocket ID login first.
- **Navidrome stays off:** every Subsonic request (`/rest`) carries the account password (or a hash of it), so it needs a strong Navidrome password before it can be published.

Tested 2026-12-13 from an address that is neither Tailscale nor home: each web page and each password login answered Pangolin's `401`; `/api/server/ping`, `/status.php`, `/ocs/…/capabilities`, the login-flow start and `/api/health` reached the app; a WebDAV request with a wrong password got Nextcloud's own `401`.

**Home Navidrome is not published** (removed 2026-10-29): it is reachable at home and over Tailscale only. It holds the only music library; the VM's Navidrome was removed on 2026-12-13.

- **Never published:** Dockhand (Docker socket), NPM admin, Backrest, Kuma, AdGuard, GPTWOL, the Nextcloud AIO admin. The Oracle Kuma monitor "Home NPM blocks the VM" checks Dockhand for that reason.
- **Real client IPs in Nextcloud:** `trusted_proxies` also lists the VM's Tailscale IP, so its brute-force protection counts each visitor, not the VM (Traefik overwrites any `X-Forwarded-For` a client sends). AIO may reset `config.php` on updates: check `occ config:system:get trusted_proxies` after one.
- **Home AdGuard:** each has the self-rewrite and the home-only rule below, so at home and on Tailscale these names go straight to home NPM, and the phone on mobile data (which still asks home AdGuard over DoT) gets the gateway.

```
 phone / friend (no Tailscale) ─► public DNS: *.yourdomain.dedyn.io → VM
   ─► GeoIP + CrowdSec ─► Traefik ─► Pocket ID ─► Pangolin resource
   ─► Tailscale (ACL: TCP 443 to the home server only) ─► home NPM ─► app
```

- **DNS (deSEC).** `*` is an A record to the VM's public IP. The apex keeps the home IP (DDNS), and the phone's DoT name is a CNAME to the apex, so DNS-over-TLS still goes home. No per-app records.
- **Pangolin resource.** Same name as at home (e.g. `bentopdf`), target `https://<HOME-TAILSCALE-IP>:443`, *TLS server name* and *Host header* set to the app's name so home NPM picks the right host (Pangolin's Traefik does not verify backend certificates, `insecureSkipVerify`; the hop runs inside Tailscale's encryption). Rule: from `100.64.0.0/10` → bypass; skip to identity provider Pocket ID. Who may open it is set per resource (roles or users).
- **Home NPM.** [`http_top.conf`](../docker/nginx-proxy-manager/data/nginx/custom/http_top.conf) maps requests from the VM's Tailscale IP to `403` unless the host is listed, and [`server_proxy.conf`](../docker/nginx-proxy-manager/data/nginx/custom/server_proxy.conf) (included by every proxy host) enforces it. A broken-into VM can reach port 443 but none of the unpublished apps. This needs NPM to see the VM's real IP: [`tailscale-docker-realip.service`](../docker/scripts/tailscale-docker-realip.service) at home keeps Tailscale from rewriting it, and the Oracle Kuma monitor "Home NPM blocks the VM" checks it.
- **Home AdGuard.** The phone asks home AdGuard over DoT everywhere, so without this it would get the home LAN address on mobile data too. A published app gets a self-rewrite (it leaves the `*.yourdomain` wildcard rewrite), then one rule that gives the home server only to questions from home, LAN or Tailscale: `||app^$dnsrewrite=<HOME-LAN-IP>,client=192.168.0.0/16|172.16.0.0/12|10.0.0.0/8|100.64.0.0/10|fd7a:115c:a1e0::/48|fe80::/10|fc00::/7|<HOME-IPV6-/64>|127.0.0.1|::1`. The Docker ranges are there because home containers also ask AdGuard (`daemon.json`): without them Collabora, Nextcloud's ExApps and Kuma reached Nextcloud through the VM. Everyone else (the phone on mobile data, a public address) gets public DNS and goes through the gateway; at home the phone still goes straight to home NPM. If home's IPv6 prefix changes, the phone at home just takes the gateway for these names until the rule is updated. Tested 2026-10-29: LAN → home, a DoT query with the phone's ClientID from outside → the VM, unpublished names → home only.
- **The home server itself** resolves through Tailscale's MagicDNS, which passes everything outside the tailnet to home AdGuard, so it gets the LAN answers too (since 2026-12-15; before, dhcpcd kept pointing it at the router, which answers with the VM). `/etc/hosts` still pins `uptimekuma.yourdomain.dedyn.io` to `127.0.0.1` / `::1`, so its cron pushes reach the home Kuma even while AdGuard is down.

To publish another app: Pangolin resource (as above), a line in `http_top.conf` plus `nginx -s reload` in the NPM container, the AdGuard self-rewrite and the home-only rule. To unpublish, undo the three.

## Music stack: radio relay only

[`docker/navidrome`](docker/navidrome/) is the home stack with `user: "1001:1001"` (the VM's `ubuntu`). Only `radio-relay` runs (built here from [`../docker/navidrome/radio-relay`](../docker/navidrome/radio-relay/)); it serves `radio.yourdomain.dedyn.io` to home Navidrome's apps away from home.

- **Navidrome and AudioMuse removed on 2026-12-13:** containers, images and data (Navidrome's database, AudioMuse's Postgres) deleted; `docker-compose.yml` and `.env` stay, so `docker compose up -d navidrome` (or the AudioMuse services) brings an empty one back. Also removed with it: the Pangolin resource, the Traefik routers and rate limits, the CrowdSec log source and `homelab/navidrome-bf`, the logrotate file, two Kuma monitors, the AdGuard self-rewrites and the dashboard links. The music library was already only at home since 2026-11-17.

## Uptime Kuma (watching home)

[`docker/uptime-kuma`](docker/uptime-kuma/) watches the home server from outside, so an alert still goes out when the home internet is down. It started as a copy of the home Kuma database, giving the same login and Discord alert, with the home monitors and history removed. It has 12 monitors. These four watch home:

- **Home internet (DoT 853)**: TCP check of the home public DoT port every 60 s (home internet, router forward, home AdGuard).
- **Home server heartbeat**: a push the home server sends every minute from its crontab, with the token in the cron line, but only while the home Kuma answers. Silence means the server is off or offline, or the home Kuma is down.
- **Oracle Backup → GDrive**: pushed by the 04:00 upload (see the schedule): up when it ran, down with the reason when it skipped or failed.
- **Home NPM blocks the VM**: every 10 min Kuma opens an unpublished home app (`dockhand`, pinned to home's Tailscale IP with `extra_hosts`, since on the VM the name resolves to the VM itself) and only `403` counts as up. A `200` means home NPM no longer sees the VM's real IP (see [the home README](../README.md#how-it-fits-together)).

The other nine watch the VM itself: HTTP checks of Radio Relay, AFK Desktop, CrowdSec, Backrest and Hawser by container name, and the pushes "Radio relay check", "Oracle reboot needed", "Host config copy" and "Oracle disk space" from the jobs in the schedule below. Push monitors for daily or weekly jobs have no retries, so one failed run alerts. Pocket ID is watched from the home Kuma ("Oracle Pocket ID (logins)", every minute over the same public path a phone uses, with a warning before the certificate expires), because this Kuma can't reach the VM's own public address. Kuma reaches the apps over `proxy-net`, and the AFK desktop over `afk-web`.

The UI is on `<TAILSCALE-IP>:3001` or `oracle-uptimekuma`, over Tailscale only. In the other direction, the home server opens Pangolin's dashboard and this Kuma's start page every minute and pushes to the home Kuma ("Oracle gateway (Pangolin)") when both answer.

## AFK corner

[`docker/afk`](docker/afk/): an Android container for Roblox and a small web desktop to watch and control it.

- **`afk-android`** ([redroid](https://github.com/remote-android/redroid-doc), Android 13, 64-bit only as A1 requires): 640×360 at 15 fps with software rendering, 5 GB memory limit, `cpu_shares` below the gateway. It needs `privileged: true` (binderfs and mounts), has no published port, and has `restart: "no"`: it is started and stopped by hand in Dockhand and stays off after a reboot or a Docker update.
- **`afk-desktop`** ([webtop](https://docs.linuxserver.io/images/docker-webtop/), Debian XFCE): a browser plus scrcpy showing the Android screen, streamed at 480p and 30 fps. No login of its own, so `oracle-afk.yourdomain.dedyn.io` is a plain Traefik router with `tailscale-only`.
- **`afk-clicker`** ([`clicker.sh`](docker/afk/clicker.sh)): while the Android window is closed, a tiny swipe every 5 s keeps Roblox from kicking the player for being idle, and every 5 minutes it keeps Android in landscape.
- **Own network** (since 2026-11-19): the desktop runs a full browser, so it is not on `proxy-net` with the other apps. It joins `afk-web`, shared only with Traefik and Kuma; the Android container and the clicker have only the stack's own network.

## Dockhand (Hawser agent)

The home Dockhand manages this VM through [Hawser](docker/hawser/) in standard mode: home connects to `<TAILSCALE-IP>:2376` with a token, and the VM never connects to home.

- **Where the compose files live.** Dockhand reads them on the home server, in `/opt/docker/oracle/<app>/` (only the compose files, the same as in [`docker/`](docker/) here; configs, scripts and data live on the VM next to them). On *Save & redeploy*, Hawser writes the compose file to `/opt/docker/<app>/` on the VM and runs it there, so relative paths like `./conf` stay on the VM. Tested with a throwaway stack: existing data and the other stacks were untouched.
- **Keep both copies identical.** Adopting changes nothing; the first redeploy overwrites the VM's compose file with the home copy.
- **Removing a stack** in Dockhand only stops its containers and forgets it; files stay.
- **Adopted:** `adguardhome`, `pangolin`, `pocket-id`, `uptime-kuma`, `crowdsec`. The home copies of `pangolin` and `pocket-id` include their `.env` (mode 600), so a redeploy can't write an empty one to the VM.
- **Hawser itself stays untracked**: redeploying the agent through itself would cut its own connection, and its token would need a copy at home. Update it over SSH.
- **Not behind the gateway.** Hawser stays on the Tailscale IP only.

## Disk (btrfs, 50 GB)

Moved on 2026-11-17 from a 150 GB ext4 boot volume to a 50 GB one with btrfs and zstd compression.

- **How.** Oracle can make a boot volume bigger but not smaller. So: *Replace boot volume* with a fresh Ubuntu image at 50 GB (keeping the old volume), replace it back, and attach the new volume to the running VM as a second disk. Then, with Docker stopped: `mkfs.btrfs`, the subvolumes, `rsync -aHAXx` of `/` (without the music) and `/boot`, an fstab by UUID, and in a chroot `update-initramfs`, `grub-install --no-nvram` and `update-grub`. Last, *Replace boot volume* with the new one. About 40 minutes of downtime, and the old volume stayed ready as the undo until the checks and a test reboot passed.
- **Layout:** the same subvolumes as home without the swap one: `@` (/), `@home`, `@opt-docker`, `@containerd`, `@docker`, `@log`, all `compress=zstd:1,noatime`. `/boot` (ext4) and the EFI partition stay separate, so GRUB never reads btrfs. 31.7 GB of files take 22 GB.
- **Speed:** Oracle's *balanced* volumes get 60 IOPS and 480 KB/s per GB, so 50 GB gives about 3,000 IOPS and 24 MB/s (150 GB gave about 72 MB/s). The VM's services barely use the disk. Image pulls and backups take longer.
- **Free storage:** the VM uses 50 of the 200 GB of Always Free block storage.
- **Snapper,** with the same limits as home: `/` keeps 7 daily and 4 weekly snapshots plus one before and after every apt run and one at each boot. `/opt/docker` keeps 6 hourly, 7 daily and 4 weekly. Backrest excludes `/opt/docker/.snapshots`.
- **Swap:** 4 GB of compressed swap in RAM (zram with zstd, `systemd-zram-generator`), no swap on disk. `vm.page-cluster = 0` in `/etc/sysctl.d/90-zram.conf`.

## Scheduled jobs (Oracle VM)

All times Europe/Berlin, read from the VM's timers and crontab. The slots match the home server ([schedule](../README.md#scheduled-jobs-home-server)): checks and cleanups at 01:00, database copies 03:00, backup 03:15, upload 04:00. OS updates install only after the backup and upload. All OS updates install themselves (the home server installs only security updates by itself), because nobody logs in here every week, but the VM never reboots by itself: a Discord alert says when a reboot is due, and I run `sudo reboot`. Rows marked *planned* are added as services move in.

| When | Job | Runs from |
|---|---|---|
| 00:00 | Log rotation (incl. Traefik's access log, 7 days kept, and the root cron jobs' logs in `/var/log/cron-logs`, [`host/logrotate-cron-logs`](host/logrotate-cron-logs): weekly or at 5 MB, 4 kept) and package-database backup (Ubuntu defaults) | systemd |
| 01:00 | Dockhand update check, as on the home server | Dockhand, through its agent |
| Mon 01:00 | Docker cleanup: images and build cache unused for 7 days (same slot as Dockhand's prune at home) | user crontab |
| 02:00 | apt: download package lists | systemd `apt-daily.timer` |
| 03:00 | Database copies: consistent `.snapshot` copies of the 6 SQLite databases (Pocket ID's `pocket-id.db` and `francis.db`, Pangolin, Kuma, CrowdSec, CrowdSec Web UI `state.db`) through SQLite's online backup, no container stop ([`host/oracle-db-snapshots.py`](host/oracle-db-snapshots.py)) | root crontab |
| 03:05 | Host config copy into `/opt/docker/host-config`, same script as home ([`host-config-backup.sh`](../docker/scripts/host-config-backup.sh), in `/usr/local/sbin`); pushes to Oracle's Kuma monitor "Host config copy" | root crontab |
| 03:15 | Backrest: backup of `/opt/docker` (Snapper snapshots, caches and Traefik's access logs excluded: Subsonic apps put the login token in the URL); keeps 7 daily, 4 weekly, 6 monthly; prune and check on the 1st at 00:00, and the check reads back 5% of the stored data, a different part each month ([`docker/backrest`](docker/backrest/)). The plan uses the local clock: a Backrest update read the old `CLOCK_UTC` literally and moved it to 04:15 from 2026-12-12 to 12-15, after the 04:00 upload, which skipped those four nights | Backrest |
| 04:00 | Upload of the Backrest repo to Google Drive (`System & Backups/Local Server Backup/oracle-backup (Backrest)`), only if tonight's database copies and backup exist ([`host/oracle-gdrive-upload.sh`](host/oracle-gdrive-upload.sh)); pushes up to Oracle's Kuma monitor "Oracle Backup → GDrive", or down with the reason (also logged) when it skips. rclone (`/root/.config/rclone/rclone.conf`) signs in with home's own Google client ID, not rclone's shared one, which rclone is retiring in 2026. Its `drive.file` scope only sees files that client made, so it can't touch anything else on the Drive | root crontab |
| 04:15 | Unattended upgrades: Ubuntu security and regular updates, and the Docker engine from Docker's repository (a Docker update restarts every container; `afk-android` has `restart: "no"` and stays off until started by hand); old kernels and unused packages removed | systemd `apt-daily-upgrade.timer` |
| 05:00, and 90 s after boot | Reboot check: if an update needs a reboot (`/var/run/reboot-required`), pushes down to Oracle's Kuma monitor "Oracle reboot needed" with the packages, so Discord gets the alert; otherwise up ([`host/reboot-needed.sh`](host/reboot-needed.sh), copied to `/opt/docker`). No automatic reboot | user crontab |
| Mon 05:15 | radio-relay: weekly test (here Traefik, not Navidrome, must reach the relay), monthly rebuild with rollback, as on the home server ([`radio-relay-rebuild.sh`](../docker/navidrome/radio-relay-rebuild.sh), copied to `/opt/docker/navidrome`); pushes to Oracle's Kuma monitor "Radio relay check" | user crontab |
| 07:20 | Disk space of `/` → Kuma "Oracle disk space", down at 85% used | user crontab |
| Mon 01:10 | GeoIP: refresh the DE and KW country lists and Google's service networks, then re-apply the 80/443 rule | systemd `geoip-allow-update.timer` |
| Every 5 min | Home IP trust: home's internet IP (`yourdomain.dedyn.io`, no subdomain) counts like Tailscale, so admin pages open from home and Pangolin lets home through without its login. When the IP changes, the old `/32` is swapped for the new one in Traefik's rules, Pangolin's resource rules and CrowdSec's `homelab` allowlist ([`host/home-ip-trust.py`](host/home-ip-trust.py)) | root crontab |
| Every 60 s | Uptime Kuma checks the home internet (public DoT port) and the apps on the VM. The home server pushes a heartbeat every minute while its own Kuma answers, and pushes to its Kuma while Oracle's gateway and Oracle's Kuma answer, so each Kuma notices when the other one dies | Uptime Kuma, home crontab |
| Hourly | Snapper snapshots of `/` and `/opt/docker`, and the cleanup of old ones | systemd `snapper-timeline.timer`, `snapper-cleanup.timer` |
| Weekly (Mon, random time) | SSD trim | systemd `fstrim.timer` |
| Daily | Traefik checks its certificates and renews them about 30 days before expiry | Traefik (Pangolin) |
| Continuous | Tailscale updates itself | Tailscale |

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

`/etc/sysctl.d/90-bbr.conf` (plus `tcp_bbr` in `/etc/modules-load.d/bbr.conf`). The VM serves the phone over mobile data, where BBR held 230–250 Mbit/s against CUBIC's 7 Mbit/s with 1 % loss (36–71 Mbit/s with 0.1 %), but ran about 10 % slower on a clean path. The home server uses BBR too since 2026-11-17: on a clean line its upload (about 51 Mbit/s) was the same with both, but a test with 100 ms delay and packet loss (as from Kuwait) showed the same gap as here (see the main README). Containers pick the setting up when they start, so Pangolin and Traefik were restarted after the change.
```
# Homelab: BBR instead of CUBIC (benchmarked 2026-11-13, Oracle -> home over Tailscale: about 10% slower at 250 Mbit/s
# on a clean path, 3-7x faster with 0.1% loss and 35x with 1% loss, as on mobile data). Queue stays fq_codel (10-bufferbloat.conf).
net.ipv4.tcp_congestion_control = bbr
```

`/etc/sysctl.d/90-tcp-tuning.conf`, the same file as home (since 2026-11-17)
```
# Homelab: keep the TCP send speed after idle pauses (music, page loads over reused connections).
net.ipv4.tcp_slow_start_after_idle = 0
# Homelab: queue less unsent data per socket, so HTTP/2 can send urgent parts (CSS, JS) first.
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
No `live-restore` since 2026-11-17, the same as home: with it, Hawser kept the old, dead Docker socket after a Docker update.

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
# AdGuard cert reload, 02:30 like at home: restarts AdGuard if Traefik (Pangolin) renewed the certificate
# PAUSED 2026-10-27 (AdGuard off): 30 2 * * * /opt/docker/adguardhome/cert-reload.sh >> /opt/docker/adguardhome/cert-reload.log 2>&1
# radio-relay: weekly test, rebuild with rollback on the first Monday of the month (navidrome/radio-relay-rebuild.sh)
15 5 * * 1 /opt/docker/navidrome/radio-relay-rebuild.sh "http://<TAILSCALE-IP>:3001/api/push/<TOKEN>" >> /opt/docker/navidrome/radio-relay-rebuild.log 2>&1
0 5 * * * /opt/docker/reboot-needed.sh "http://<TAILSCALE-IP>:3001/api/push/<TOKEN>" >/dev/null 2>&1
@reboot sleep 90 && /opt/docker/reboot-needed.sh "http://<TAILSCALE-IP>:3001/api/push/<TOKEN>" >/dev/null 2>&1
# Disk space of / -> Kuma "Oracle disk space" (down at 85% used, like home's disk-health.sh)
20 7 * * * u=$(df --output=pcent / | tail -1 | tr -dc 0-9); s=up; [ "$u" -ge 85 ] && s=down; curl -fsS -m 10 -G -o /dev/null "http://<TAILSCALE-IP>:3001/api/push/<TOKEN>" --data-urlencode "status=$s" --data-urlencode "msg=/ is $u percent used"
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

`glance-agent` container ([compose](docker/glance-agent/docker-compose.yml)): [Glance agent](https://github.com/glanceapp/agent) that gives the home Dynacat "Oracle Server" widget the VM's CPU, RAM and disk usage. Tailscale only (`<TAILSCALE-IP>:27973`), every request needs the `TOKEN` from `.env`, read-only, no capabilities. The empty `disk/` folder is mounted so the agent can report the boot volume.

`oracle-keepalive` container ([compose](docker/oracle-keepalive/docker-compose.yml), [script](docker/oracle-keepalive/keepalive.py)): temporary guard against Oracle's idle reclaim, which stops an Always Free VM when CPU, network and memory all stay under 20% for 7 days. It holds 2 GB of RAM (about 35% of the VM in use), locked with `mlockall` (`ulimits: memlock: -1`) because zram had swapped most of an untouched ballast out, which dropped memory use below the line; if locking fails it rewrites every page each hour. It also runs a light CPU burst for 12 minutes each hour at the lowest CPU priority, with no network and a read-only filesystem. It runs as a container so Dockhand shows it. Remove it once real services keep the VM busy: `docker compose down` in `/opt/docker/oracle-keepalive`, then delete the folder.

`/etc/logrotate.d/pangolin-traefik`: see [`host/logrotate-pangolin-traefik`](host/logrotate-pangolin-traefik) (daily, 7 kept, `copytruncate` because Traefik keeps the file open).

`/etc/cloud/cloud.cfg.d/99-homelab-hostname.cfg`: hostname `oracle-homelab` (same as its Tailscale name and the Oracle instance name), kept across reboots
```yaml
# Homelab: keep our own hostname (cloud-init would reset it to the Oracle name on boot)
preserve_hostname: true
hostname: oracle-homelab
fqdn: oracle-homelab
```

Also: `rpcbind` disabled and masked (it listened on port 111 for nothing), timezone Europe/Berlin, `tailscale set --auto-update=true`, and `tailscale set --snat-subnet-routes=false`. Without that last one, Tailscale rewrites the source address of Tailscale connections to Docker's gateway (172.23.0.1) whenever its firewall rules land in front of Docker's (for example after an auto-update), and every "Tailscale only" rule answers 403. The VM routes no subnets, so nothing else changes.

## Connecting

Tailscale on, then `ssh ubuntu@<TAILSCALE-IP>` with that device's own key. The public IP has no SSH.
