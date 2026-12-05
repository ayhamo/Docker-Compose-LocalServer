#!/bin/bash
# adb + scrcpy to show and control the Android container (afk-android) inside this desktop
if ! command -v scrcpy >/dev/null; then
  apt-get update -qq && apt-get install -y -qq --no-install-recommends scrcpy adb > /dev/null
fi
