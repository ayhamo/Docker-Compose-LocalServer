#!/bin/sh
# GeoIP allow-list for the public web ports: only these countries may reach 80/443 (NPM).
# DoT 853, Tailscale and SSH (Tailscale only) are not affected. Country lists from ipdeny.com,
# cached in /etc/geoip-allow/ so a failed download keeps the last good list.
# Also allowed: Google's own service networks (goog.json minus the Google Cloud customer ranges in
# cloud.json, both from gstatic.com), so Google Home can reach Home Assistant's two token-only paths.
# Anyone can send requests from those networks (Apps Script UrlFetch), so apply also writes a Traefik
# router (block "google-only-ha" in dynamic_config.yml) that answers 403 to Google's networks on
# everything except those two paths.
#   geoip-allow.sh update   download fresh lists, then apply (weekly timer)
#   geoip-allow.sh apply    load the cached lists and make sure the rule is in place (at boot)
#   geoip-allow.sh off      remove the rule (everyone may reach 80/443 again)
#   geoip-allow.sh status
set -eu
COUNTRIES="de kw"
DIR=/etc/geoip-allow
SET=geo-allow
IF=enp0s6
RULE="DOCKER-USER -i $IF -p tcp -m multiport --dports 80,443 -m set ! --match-set $SET src -j DROP"
DYN=/opt/docker/pangolin/config/traefik/dynamic_config.yml   # Traefik watches it and reloads on change
HA_HOST=ha.yourdomain.dedyn.io

case "${1:-apply}" in
update)
  for c in $COUNTRIES; do
    if curl -fsS -m 60 -o "$DIR/$c.zone.new" "https://www.ipdeny.com/ipblocks/data/aggregated/$c-aggregated.zone" \
        && [ "$(grep -c / "$DIR/$c.zone.new")" -gt 10 ]; then
      mv "$DIR/$c.zone.new" "$DIR/$c.zone"
    else
      rm -f "$DIR/$c.zone.new"; echo "[$(date)] $c: download failed, keeping the cached list"
    fi
  done
  # Google services: goog.json minus cloud.json (customer VMs stay blocked), IPv4 only like the rule
  if curl -fsS -m 60 -o "$DIR/goog.json" https://www.gstatic.com/ipranges/goog.json \
      && curl -fsS -m 60 -o "$DIR/cloud.json" https://www.gstatic.com/ipranges/cloud.json \
      && python3 - "$DIR" <<'PY'
import ipaddress, json, sys
d = sys.argv[1]
def nets(f):
    return [ipaddress.ip_network(p["ipv4Prefix"]) for p in json.load(open(f"{d}/{f}"))["prefixes"] if "ipv4Prefix" in p]
cloud = nets("cloud.json")
out = []
for g in nets("goog.json"):
    parts = [g]
    for c in cloud:
        nxt = []
        for p in parts:
            if c.subnet_of(p):
                nxt.extend(p.address_exclude(c))
            elif not p.subnet_of(c):
                nxt.append(p)
        parts = nxt
    out.extend(parts)
out = list(ipaddress.collapse_addresses(out))
if len(out) < 20:
    sys.exit(1)
open(f"{d}/google.zone.new", "w").write("".join(f"{n}\n" for n in out))
PY
  then
    mv "$DIR/google.zone.new" "$DIR/google.zone"
  else
    rm -f "$DIR/google.zone.new"; echo "[$(date)] google: download failed, keeping the cached list"
  fi
  rm -f "$DIR/goog.json" "$DIR/cloud.json"
  exec "$0" apply
  ;;
apply)
  n=$(cat "$DIR"/*.zone 2>/dev/null | grep -c / || true)
  # Fail-safe: never block with an empty or broken list
  [ "$n" -gt 1000 ] || { echo "[$(date)] only $n networks cached, NOT applying"; exit 1; }
  ipset create "$SET" hash:net maxelem 262144 -exist
  ipset create "$SET-new" hash:net maxelem 262144 -exist
  ipset flush "$SET-new"
  cat "$DIR"/*.zone | grep / | sed "s/^/add $SET-new /" | ipset restore -exist
  ipset swap "$SET-new" "$SET"
  ipset destroy "$SET-new"
  iptables -C $RULE 2>/dev/null || iptables -I $RULE
  echo "[$(date)] applied: $n networks ($COUNTRIES, Google services) may reach 80/443"
  # Traefik: Google's networks only for Home Assistant's two Google paths. Rewritten only when the list changed.
  python3 - "$DIR/google.zone" "$DYN" "$HA_HOST" <<'PY'
import re, sys
zone, dyn, ha = sys.argv[1:]
nets = [l.strip() for l in open(zone) if "/" in l]
if len(nets) < 20:
    sys.exit(f"[google-only-ha] only {len(nets)} Google networks cached, Traefik block left as it is")
ips = "\n        || ".join(f"ClientIP(`{n}`)" for n in nets)
block = f"""    # BEGIN google-only-ha (written by geoip-allow.sh from {zone}: change the script, not this block)
    # Google's service networks pass the GeoIP filter for Google Home only. Anyone can send requests from them
    # (Apps Script UrlFetch), so everything except Home Assistant's two Google paths gets the styled 403.
    google-only-ha:
      rule: >-
        !(Host(`{ha}`) && (PathPrefix(`/api/google_assistant`) || Path(`/auth/token`)))
        && ({ips})
      priority: 20000
      service: error-pages
      entryPoints: [websecure]
      middlewares: [show-403]
      tls:
        certResolver: letsencrypt
    # END google-only-ha
"""
text = open(dyn).read()
pat = re.compile(r"    # BEGIN google-only-ha.*?    # END google-only-ha\n", re.S)
if pat.search(text):
    new = pat.sub(lambda m: block, text)
else:
    new = text.replace("\n  routers:\n", "\n  routers:\n" + block, 1)
if new == text:
    sys.exit(0)
if "google-only-ha:" not in new:
    sys.exit("[google-only-ha] no 'routers:' section found, Traefik block NOT written")
with open(dyn, "w") as f:   # same file (inode), so Traefik's watch sees the change
    f.write(new)
print(f"[google-only-ha] Traefik block written: {len(nets)} Google networks")
PY
  ;;
off)
  while iptables -C $RULE 2>/dev/null; do iptables -D $RULE; done
  echo "[$(date)] rule removed: 80/443 open to all countries"
  ;;
status)
  iptables -C $RULE 2>/dev/null && echo "rule: ACTIVE" || echo "rule: off"
  ipset list "$SET" -terse 2>/dev/null | grep -E "Number of entries" || echo "set: missing"
  ;;
esac
