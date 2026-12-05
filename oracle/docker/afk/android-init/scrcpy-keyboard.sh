#!/system/bin/sh
# Runs inside the Android container (afk-android) as an init service (scrcpy-keyboard.rc).
# The Android window (scrcpy --keyboard=uhid) creates a real keyboard named "scrcpy"; Roblox ignores Android's virtual
# keyboard, so WASD needs that one. This container only builds /dev at boot, so its /dev/input node is made here.
# Only this container's own /dev is touched. The setgid directory gives new nodes the input group at once.
chown 0:3011 /dev/uhid   # Docker made this node root-only; scrcpy runs as Android's shell user (group uhid 3011)
chmod 660 /dev/uhid
mkdir -p /dev/input
chown 0:1004 /dev/input
chmod 2755 /dev/input
while true; do
  for e in /sys/class/input/event*; do
    [ -e "$e/dev" ] || continue
    [ "$(cat "$e/device/name" 2>/dev/null)" = scrcpy ] || continue
    k=${e##*/}
    [ -e "/dev/input/$k" ] && continue
    d=$(cat "$e/dev")
    mknod -m 660 "/dev/input/$k" c "${d%%:*}" "${d##*:}"
  done
  for n in /dev/input/event*; do
    [ -e "$n" ] || continue
    [ -e "/sys/class/input/${n##*/}" ] || rm -f "$n"
  done
  sleep 1
done
