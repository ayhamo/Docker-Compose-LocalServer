#!/bin/sh
# Read-only btrfs snapshot of /opt/docker for Backrest, from root's cron at 03:13 (Backrest runs at 03:15).
# Backrest's container mounts /srv/backup-snap as /opt, so it backs up this frozen copy under the usual
# /opt/docker paths. Every SQLite database and its -wal file then come from the same instant (like a power cut,
# which SQLite recovers from) instead of being copied seconds apart while Home Assistant, Kuma or NPM write.
# The time stamp goes in first so the snapshot carries it: Backrest's start hook refuses a snapshot older than
# 2 hours, so a night where this fails gives a failed backup (Kuma alerts), never an old or empty copy.
# The snapshot stays until the next night (it only holds what changed since 03:13).
set -eu
SNAP=/srv/backup-snap/docker
mkdir -p /srv/backup-snap
date +%s > /opt/docker/.backup-snapshot-time
if [ -d "$SNAP" ]; then btrfs subvolume delete "$SNAP" >/dev/null; fi
btrfs subvolume snapshot -r /opt/docker "$SNAP" >/dev/null
echo "$(date '+%F %T') snapshot OK"
