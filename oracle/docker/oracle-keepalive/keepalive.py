# Oracle Always Free idle-reclaim guard (temporary, until real services keep the VM busy).
# Oracle reclaims an idle A1 VM only when CPU (95th pct), network AND memory all stay < 20% for 7 days.
# Memory: hold ~2 GB of RAM, locked (mlockall) so zram can't swap it out. If locking fails, the pages are
# touched again every hour, which pulls swapped-out pages back in. Random bytes, so zram couldn't shrink them either.
# CPU: 12 min per hour at ~50% of one core (lowest CPU priority, cpu_shares 2).
import ctypes, os, time

HOLD_MB = 2048
PAGE = 4096
ballast = bytearray(HOLD_MB * 1024 * 1024)
for off in range(0, len(ballast), 1 << 20):           # fill in 1 MB steps (no second 2 GB copy)
    ballast[off:off + (1 << 20)] = os.urandom(1 << 20)

MCL_CURRENT, MCL_FUTURE = 1, 2
locked = ctypes.CDLL(None, use_errno=True).mlockall(MCL_CURRENT | MCL_FUTURE) == 0
print("ballast locked in RAM" if locked else f"mlockall failed (errno {ctypes.get_errno()}), touching pages hourly", flush=True)

def touch():                                           # one write per page: swapped-out pages come back
    for off in range(0, len(ballast), PAGE):
        ballast[off] ^= 1

while True:
    touch()
    end = time.time() + 12 * 60
    while time.time() < end:                           # burst: 50 ms busy, 50 ms idle
        t = time.time() + 0.05
        while time.time() < t:
            pass
        time.sleep(0.05)
    time.sleep(48 * 60)                                # rest of the hour idle
