#!/bin/sh
# Tells Uptime Kuma whether the home server's disks look healthy. Root cron, daily at 05:10.
# Kuma monitor "Home disk health": down = a problem (Discord alert with the details), up = all fine.
# Checks: SMART overall health, the early-failure counters and last self-test of every disk, NVMe wear, the btrfs error
# counters of / and the result of the last monthly scrub, free space on / and /mnt/hdd, and that every
# "nofail" disk in fstab is really mounted.
# The first argument is the Kuma push URL (kept in the cron line).
# Cron runs with PATH=/usr/bin:/bin; smartctl lives in /usr/sbin.
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
problems=""
summary=""
add() { problems="${problems:+$problems; }$1"; }

if command -v smartctl >/dev/null; then
  for dev in $(lsblk -dnpo NAME,TYPE | awk '$2=="disk"{print $1}'); do
    name=${dev#/dev/}
    out=$(smartctl -H -A "$dev" 2>&1)
    echo "$out" | grep -qE "SMART support is: Unavailable|Unable to detect device type" && continue
    echo "$out" | grep -qE "PASSED|SMART Health Status: OK" || add "$name: SMART health not PASSED"
    case $name in
      nvme*)
        crit=$(echo "$out" | awk -F: '/Critical Warning/{gsub(/ /,"",$2); print $2}')
        media=$(echo "$out" | awk -F: '/Media and Data Integrity Errors/{gsub(/[ ,]/,"",$2); print $2}')
        used=$(echo "$out" | awk -F: '/Percentage Used/{gsub(/[ %]/,"",$2); print $2}')
        [ "${crit:-0x00}" != "0x00" ] && add "$name: critical warning $crit"
        [ "${media:-0}" -gt 0 ] && add "$name: $media media errors"
        [ "${used:-0}" -ge 80 ] && add "$name: ${used}% worn"
        summary="$summary $name ${used}% worn,"
        ;;
      *)
        for attr in Reallocated_Sector_Ct Current_Pending_Sector Offline_Uncorrectable; do
          v=$(echo "$out" | awk -v a=$attr '$2==a{print $10}')
          [ "${v:-0}" -gt 0 ] && add "$name: $attr=$v"
        done
        # newest entry of the self-test log (smartd runs them: short weekly, long monthly)
        st=$(smartctl -l selftest "$dev" 2>/dev/null | awk '/^# *1 /{$1=$2=""; print; exit}' | sed 's/^ *//; s/  */ /g')
        echo "$st" | grep -q "failure" && add "$name: last self-test: $st"
        summary="$summary $name ok,"
        ;;
    esac
  done
else
  summary=" no SMART (VM),"
fi

# btrfs: error counters (a failing command must not read as "0 errors") and the last scrub
if stats=$(btrfs device stats / 2>&1); then
  errs=$(echo "$stats" | awk '$2!=0' | paste -sd ' ' -)
  [ -n "$errs" ] && add "btrfs errors: $errs"
else
  add "btrfs device stats failed: $stats"
fi
scrub=$(btrfs scrub status / 2>/dev/null)
echo "$scrub" | grep -q "Error summary:" && ! echo "$scrub" | grep -q "no errors found" \
  && add "btrfs scrub found errors: $(echo "$scrub" | grep 'Error summary:' | sed 's/^ *//')"

# free space (alert at 85% used) and disks that boot may skip ("nofail")
for m in / /mnt/hdd; do
  mountpoint -q "$m" || continue
  pct=$(df --output=pcent "$m" | tail -1 | tr -dc 0-9)
  [ "$pct" -ge 85 ] && add "$m ${pct}% full"
  summary="$summary $m ${pct}% used,"
done
for m in $(awk '$1 !~ /^#/ && $4 ~ /nofail/ {print $2}' /etc/fstab); do
  mountpoint -q "$m" || add "$m not mounted"
done

if [ -n "$problems" ]; then
  status=down; msg="$problems"
else
  status=up; msg="Disks fine:${summary%,}, btrfs 0 errors"
fi
echo "$(date '+%F %T') $status $msg"
curl -fsS -m 10 -G -o /dev/null "$1" --data-urlencode "status=$status" --data-urlencode "msg=$msg"
