"""Places and live-location geofencing (pure maths, no tokens)."""
from __future__ import annotations

import logging
import math
import threading
import time

from . import reminders, store

log = logging.getLogger("companion.geo")
EXIT_FACTOR = 1.5   # hysteresis: must go 1.5x radius away before counting as "left"
MILE = 1609.344

# Home is learned silently from accurate live fixes taken while the phone is on the home Wi-Fi
HOME_RADIUS = 120
LEARN_ACC = 50       # only fixes at least this accurate (m); None counts as OK
LEARN_EVERY = 120    # one sample per 2 min (live updates arrive every few seconds)
LEARN_SPREAD = 75    # every sample within this of the centroid (m)
LEARN_MIN, LEARN_SPAN, LEARN_KEEP = 5, 600, 20
_learn_lock = threading.Lock()


def meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6_371_000 * math.asin(math.sqrt(min(1.0, h)))


def home_place() -> dict | None:
    return store.one("SELECT * FROM places WHERE name='Home' COLLATE NOCASE")


def live_fix(max_age_s: float) -> dict | None:
    """Latest live-location fix {lat, lon, ts, acc} if no older than max_age_s (dropped pins never count)."""
    f = store.kv_get("last_live") or store.kv_get("last_location")
    if not f or not f.get("live") or time.time() - (f.get("ts") or 0) > max_age_s:
        return None
    return f


def live_distance_from_home(max_age_s: float) -> float | None:
    home, f = home_place(), live_fix(max_age_s)
    return meters(f["lat"], f["lon"], home["lat"], home["lon"]) if home and f else None


def _distance_words(m: float) -> str:
    if m < 0.3 * MILE:
        return f"{max(50, round(m / 50) * 50)} m"
    mi = m / MILE
    n = str(round(mi)) if mi > 10 else f"{mi:.1f}".rstrip("0").rstrip(".")
    return f"{n} mile" + ("" if n == "1" else "s")


def where_phrase() -> str:
    """'at Home' / 'about 400 m from Home' / 'about 2.3 miles from Work' from a fresh live fix, else ''."""
    try:
        f = live_fix(30 * 60)
        ps = store.rows("SELECT * FROM places") if f else []
        if not ps:
            return ""
        near = sorted((meters(f["lat"], f["lon"], p["lat"], p["lon"]), p["name"], p["radius_m"]) for p in ps)
        inside = [x for x in near if x[0] <= x[2]]
        if inside:
            return f"at {inside[0][1]}"
        d, name, _ = near[0]
        return f"about {_distance_words(d)} from {name}" if d <= 30_000 else ""
    except Exception:
        log.exception("where_phrase failed")
        return ""


def add_place(name: str, lat: float, lon: float, radius_m: float = 150) -> dict:
    name = name.strip()[:60]
    if not name:
        raise ValueError("place name required")
    radius_m = max(50.0, min(float(radius_m or 150), 2000.0))
    store.run("INSERT INTO places(name,lat,lon,radius_m,created_at) VALUES(?,?,?,?,?) "
              "ON CONFLICT(name) DO UPDATE SET lat=excluded.lat, lon=excluded.lon, radius_m=excluded.radius_m",
              (name, float(lat), float(lon), radius_m, time.time()))
    p = store.one("SELECT * FROM places WHERE name=? COLLATE NOCASE", (name,))
    # seed inside/outside from where the user actually is (live fix beats a dropped pin) so saving a
    # place you're standing in -- or re-pinning one you're not -- doesn't fire anything
    last = live_fix(10 * 60) or store.kv_get("last_location")
    if last:
        inside = meters(last["lat"], last["lon"], p["lat"], p["lon"]) <= p["radius_m"]
        states = store.kv_get("place_state", {})
        states[str(p["id"])] = inside
        store.kv_set("place_state", states)
    return p


def remove_place(name: str) -> bool:
    p = store.one("SELECT id FROM places WHERE name=? COLLATE NOCASE", (name,))
    if not p:
        return False
    store.run("UPDATE reminders SET status='cancelled' WHERE place_id=? AND status='pending'", (p["id"],))
    store.run("DELETE FROM places WHERE id=?", (p["id"],))
    return True


def places() -> list[dict]:
    out = store.rows("SELECT * FROM places ORDER BY name")
    for p in out:
        p["pending"] = store.one("SELECT COUNT(*) n FROM reminders WHERE place_id=? AND status='pending'",
                                 (p["id"],))["n"]
    return out


def _learn_home(lat: float, lon: float, acc: float | None, now: float) -> None:
    """No 'Home' yet: sample accurate live fixes taken while the phone is on the home Wi-Fi; once
    >=5 samples over >=10 min agree within 75 m, save their centroid as Home. Silent."""
    if acc is not None and acc > LEARN_ACC:
        return
    pres = store.kv_get("presence", {})
    if pres.get("state") != "home" or now - (pres.get("last_seen") or 0) > 120:
        return
    if not _learn_lock.acquire(blocking=False):
        return
    try:
        samples = store.kv_get("home_samples", [])
        if samples and now - samples[-1][2] < LEARN_EVERY:
            return
        samples = (samples + [[lat, lon, now]])[-LEARN_KEEP:]
        while True:  # too spread out (moved, or a bad fix): drop the oldest until they agree
            c = (sum(s[0] for s in samples) / len(samples), sum(s[1] for s in samples) / len(samples))
            spread = max(meters(s[0], s[1], *c) for s in samples)
            if spread <= LEARN_SPREAD:
                break
            samples.pop(0)
        if len(samples) >= LEARN_MIN and samples[-1][2] - samples[0][2] >= LEARN_SPAN:
            add_place("Home", c[0], c[1], HOME_RADIUS)
            store.log_event("home_learned", f"{len(samples)} fixes over {(samples[-1][2] - samples[0][2]) / 60:.0f} "
                                            f"min, spread {spread:.0f} m")
            store.kv_set("home_samples", [])
            log.info("learned Home from %d live fixes", len(samples))
        else:
            store.kv_set("home_samples", samples)
    finally:
        _learn_lock.release()


def on_location(lat: float, lon: float, live: bool, accuracy: float | None = None) -> list[str]:
    """Record a position and fire place reminders whose fence was crossed. Returns fired place names."""
    now = time.time()
    fix = {"lat": lat, "lon": lon, "ts": now, "live": live, "acc": accuracy}
    store.kv_set("last_location", fix)
    if live:
        store.kv_set("last_live", fix)
        store.kv_set("live_location_active", now)
    elif live_fix(10 * 60):
        return []  # a pin dropped while live location runs is a place being shared, not where the user is
    states: dict = store.kv_get("place_state", {})
    fired = []
    ps = store.rows("SELECT * FROM places")
    for p in ps:
        d = meters(lat, lon, p["lat"], p["lon"])
        key = str(p["id"])
        was_inside = states.get(key)
        if d <= p["radius_m"]:
            inside = True
        elif d >= p["radius_m"] * EXIT_FACTOR:
            inside = False
        else:
            inside = was_inside if was_inside is not None else False
        states[key] = inside
        if was_inside is None or was_inside == inside:
            continue  # first sighting establishes state; only real crossings fire
        kind = "place_enter" if inside else "place_exit"
        store.log_event(kind, p["name"])
        ready = reminders.trigger_ready(kind, p["id"])
        if ready:
            verb = "You're at" if inside else "You've left"
            reminders.fire(ready, header=f"{verb} {p['name']}" if len(ready) > 1 else None)
            fired.append(p["name"])
    store.kv_set("place_state", states)
    if live and not any(p["name"].lower() == "home" for p in ps):
        try:
            _learn_home(lat, lon, accuracy, now)
        except Exception:
            log.exception("home learning failed")
    return fired
