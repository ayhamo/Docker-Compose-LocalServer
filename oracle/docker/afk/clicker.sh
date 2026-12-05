#!/bin/sh
# Anti-AFK fallback for Roblox in afk-android, for when the Android window is closed: every INTERVAL seconds a tiny
# touch swipe (a few pixels, alternating left/right) on an empty spot (X,Y on the 640x360 screen), only while Roblox
# is the app on screen. While the Android window is open, its real keyboard ("scrcpy") exists and the desktop's
# afk-keepalive.sh presses Right Ctrl through it instead: Roblox ignores injected keys and mouse clicks for its idle
# kick, and touches would switch the game to its touch layout while you watch.
# Every 5 minutes it also keeps Android landscape-only (apps asking for portrait are ignored); Android forgets that on restart.
apk add -q android-tools > /dev/null
dev=afk-android:5555
dir=4
n=0
while true; do
  adb connect "$dev" > /dev/null 2>&1
  if [ $((n % 60)) -eq 0 ]; then
    adb -s "$dev" shell wm set-ignore-orientation-request true > /dev/null 2>&1
  fi
  adb -s "$dev" shell "
    dumpsys window | grep -q 'mCurrentFocus.*com.roblox.client' || exit 0
    dumpsys input | grep -qE '^ +Device [0-9]+: scrcpy\$' && exit 0
    input swipe $X $Y $((X + dir)) $Y 120
  " > /dev/null 2>&1
  dir=$((-dir))
  n=$((n + 1))
  sleep "$INTERVAL"
done
