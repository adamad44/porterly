"""Home presence from the phone's Wi-Fi MAC (ARP), same technique as wifi-watch, sharpened by live location.

- Wi-Fi: "away" after AWAY_AFTER_MIN unseen, unless a fresh live fix inside Home vetoes it.
- Live leave: off the Wi-Fi >=2 min and a fresh live fix (newer than the last sighting) clearly away
  from Home -> away now, leave reminders fire on time instead of 15 min late.
- Live arrival: away and a fresh, accurate live fix inside Home -> home (no need to wait for the Wi-Fi).
- Flap guard: a Wi-Fi-only "away" undone within 10 min was the phone dozing, not a trip: restore
  "home" quietly, no welcome-home reminders.
"""
from __future__ import annotations

import logging
import socket
import subprocess
import threading
import time

from . import config, geo, reminders, store

log = logging.getLogger("companion.presence")
SEEN_STATES = {"REACHABLE", "DELAY", "PROBE"}  # freshly confirmed; STALE alone is not proof
FAST_LEAVE_S = 120          # off the Wi-Fi this long + a live fix clearly away = left
LEAVE_FIX_AGE = 10 * 60     # live fix must be this fresh to prove a leave
ARRIVE_FIX_AGE = 5 * 60     # ...and this fresh to prove an arrival
ARRIVE_ACC = 100            # ignore vaguer fixes for arrivals (m)
FLAP_S = 10 * 60            # Wi-Fi-only "away" undone within this = phone dozed, not a trip


def _poke(ip: str) -> None:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.2)
        s.sendto(b"", (ip, 9))
        s.close()
    except Exception:
        pass


def _neigh() -> list[tuple[str, str, str]]:
    try:
        out = subprocess.run(["ip", "neigh", "show"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return []
    res = []
    for line in out.splitlines():
        parts = line.split()
        if "lladdr" not in parts:
            continue
        res.append((parts[0], parts[parts.index("lladdr") + 1].lower(), parts[-1].upper()))
    return res


def phone_seen() -> tuple[bool, str | None]:
    """Poke the phone's known IPs and report whether its MAC answered ARP just now."""
    macs = config.phone_macs()
    if not macs:
        return False, None
    ips = {ip for ip, mac, _ in _neigh() if mac in macs}
    ips.add(config.get("PHONE_IP", "192.168.0.50"))
    for ip in ips:
        _poke(ip)
    time.sleep(6)  # STALE -> DELAY -> PROBE -> REACHABLE/FAILED takes a few seconds
    for ip, mac, state in _neigh():
        if mac in macs and state in SEEN_STATES:
            return True, ip
    return False, None


def _live_says_home() -> bool:
    """A fresh live-location fix inside the saved 'Home' place vetoes a Wi-Fi 'away'
    (phones drop off Wi-Fi while asleep)."""
    try:
        home, f = geo.home_place(), geo.live_fix(20 * 60)
        return bool(home and f and geo.meters(f["lat"], f["lon"], home["lat"], home["lon"]) <= home["radius_m"] * 1.5)
    except Exception:
        log.exception("live veto check failed")
        return False


def _live(anchor: float, away_at: float) -> tuple[bool, bool]:
    """(clearly left, clearly back) from the latest live fix vs Home. 'Left' needs a fix newer than the
    last moment we knew the phone was home; 'back' needs one newer than the away decision."""
    try:
        home, f = geo.home_place(), geo.live_fix(LEAVE_FIX_AGE)
        if not home or not f:
            return False, False
        d = geo.meters(f["lat"], f["lon"], home["lat"], home["lon"])
        acc = f.get("acc") or 0
        far = f["ts"] > anchor and d - acc >= max(250.0, home["radius_m"] * geo.EXIT_FACTOR)
        back = (f["ts"] > away_at and time.time() - f["ts"] <= ARRIVE_FIX_AGE and acc <= ARRIVE_ACC
                and d <= home["radius_m"])
        return far, back
    except Exception:
        log.exception("live presence check failed")
        return False, False


def _arrive(st: dict, now: float, state: str | None, by: str, ip: str | None) -> None:
    away_at = st.get("away_at") or 0
    flap = state == "away" and st.get("away_by") == "wifi" and now - away_at <= FLAP_S
    since = (st.get("home_since") or now) if flap else now
    for k in ("away_by", "away_at", "home_since"):
        st.pop(k, None)
    st.update(state="home", since=since, home_by=by)
    store.kv_set("presence", st)
    if flap:  # phone dozed off the Wi-Fi: never really left, so no "welcome home"
        store.run("UPDATE events SET kind='leave_flap' WHERE kind='leave' AND ts>=?", (away_at - 1,))
        store.log_event("flap", f"{by} after {int(now - away_at)}s")
        log.info("presence flap ignored (%s)", by)
        return
    if state == "away":  # a real return (not the first observation after start)
        store.log_event("arrive", ip or by)
        log.info("arrived home (%s)", by)
        ready = reminders.trigger_ready("arrive")
        if ready:
            reminders.fire(ready, header="🏠 Welcome home" if len(ready) > 1 else None)


def _leave(st: dict, now: float, state: str | None, since: float, by: str) -> None:
    prev = st.get("since") if state == "home" else None
    st.pop("home_by", None)
    st.update(state="away", since=since or now, away_by=by, away_at=now, home_since=prev)
    store.kv_set("presence", st)
    if state == "home":
        store.log_event("leave", by)
        log.info("left home (%s)", by)
        ready = reminders.trigger_ready("leave")
        if ready:
            reminders.fire(ready, header="🚪 Before you go" if len(ready) > 1 else None)


def tick() -> None:
    seen, ip = phone_seen()
    now = time.time()
    st = store.kv_get("presence", {})
    if seen:
        st["last_seen"] = now
        st["ip"] = ip
    state = st.get("state")
    # last moment we knew the phone was home: on the Wi-Fi, or a live-location arrival
    anchor = max(st.get("last_seen") or 0, (st.get("since") or 0) if state == "home" else 0)
    far, back = _live(anchor, st.get("away_at") or 0)
    if state == "away" and far and st.get("away_by") == "wifi":
        st["away_by"] = "wifi+live"  # live location confirms a real trip, so it can't be a flap
    if state != "home" and (seen or (state == "away" and back)):
        _arrive(st, now, state, "wifi" if seen else "live", ip if seen else None)
        return
    if not seen and state != "away":
        if far and now - anchor >= FAST_LEAVE_S:
            _leave(st, now, state, anchor, "live")
            return
        if now - anchor >= config.away_after_s() and not _live_says_home():
            _leave(st, now, state, anchor, "wifi")  # left at roughly the last time we saw the phone
            return
    store.kv_set("presence", st)


def loop(stop: threading.Event, every: int = 30) -> None:
    while not stop.is_set():
        try:
            tick()
        except Exception:
            log.exception("presence tick failed")
        stop.wait(every)
