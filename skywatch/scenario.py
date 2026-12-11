"""Simulated days at the yard. Each tick is one minute of drone time: a telemetry sample plus,
in flight, a text description of what the camera sees (standing in for a VLM caption).

Days:
  standard  nine patrols, mostly routine, with a midnight loiterer, repeat truck visits, an unattended
            bag, an after-hours truck, a night-time break-in and a fire
  quiet     an ordinary day with nothing to report (the agent should stay silent)
  busy      a stress day: hourly patrols all day, hundreds of random captions (some dropped), two
            incidents hidden in the noise. Used to check volume, noise and speed.
"""
from __future__ import annotations

import math
import random

from . import config

CRUISE_ALT = 32.0
TRACK_ALT = 24.0
CHARGE_PER_MIN = 2.0

SCENARIOS = {
    "standard": {"label": "Standard day", "blurb": "Nine patrols with a break-in and a fire at night."},
    "quiet": {"label": "Quiet day", "blurb": "Routine traffic only. The agent should stay silent."},
    "busy": {"label": "Busy stress day", "blurb": "Hourly patrols, hundreds of captions, two incidents in the noise."},
}


def hm(h, m=0):
    return h * 60 + m


def _mission(name, takeoff, land, wps):
    return dict(name=name, takeoff=takeoff, land=land, wp=wps)


# ---------------------------------------------------------------------------------- standard day
MISSIONS = [
    _mission("Midnight patrol", 0, 19, [(1, "main_gate"), (6, "parking_lot"), (9, "garage"), (12, "main_building"), (16, "rear_fence")]),
    _mission("Dawn patrol", hm(6, 40), hm(7, 5), [(hm(6, 43), "main_gate"), (hm(6, 50), "parking_lot"), (hm(6, 56), "main_building"), (hm(7, 1), "storage_yard")]),
    _mission("Morning patrol", hm(9), hm(9, 26), [(hm(9, 2), "main_gate"), (hm(9, 8), "loading_dock"), (hm(9, 14), "main_building"), (hm(9, 20), "parking_lot")]),
    _mission("Midday patrol", hm(11, 54), hm(12, 20), [(hm(11, 56), "main_gate"), (hm(12, 0), "garage"), (hm(12, 4), "loading_dock"), (hm(12, 9), "main_building"), (hm(12, 13), "main_gate")]),
    _mission("Afternoon patrol", hm(14, 56), hm(15, 22), [(hm(14, 58), "main_gate"), (hm(15, 3), "loading_dock"), (hm(15, 8), "parking_lot"), (hm(15, 16), "main_building")]),
    _mission("Evening patrol", hm(17, 28), hm(17, 50), [(hm(17, 30), "main_gate"), (hm(17, 35), "loading_dock"), (hm(17, 41), "garage"), (hm(17, 46), "parking_lot")]),
    _mission("After-hours patrol", hm(19, 33), hm(19, 58), [(hm(19, 35), "main_gate"), (hm(19, 40), "parking_lot"), (hm(19, 46), "garage"), (hm(19, 52), "main_building")]),
    _mission("Night patrol", hm(21, 1), hm(21, 22), [(hm(21, 3), "main_gate"), (hm(21, 8), "garage"), (hm(21, 14), "storage_yard"), (hm(21, 18), "main_building")]),
    _mission("Incident patrol", hm(22, 54), hm(23, 57), [(hm(22, 56), "main_gate"), (hm(23, 2), "main_building"), (hm(23, 8), "rear_fence"), (hm(23, 13), "storage_yard"),
                                                         (hm(23, 29), "main_gate"), (hm(23, 36), "storage_yard"), (hm(23, 46), "rear_fence"), (hm(23, 52), "main_gate")]),
]

FRAMES = {
    hm(0, 1): "Person in dark hoodie loitering near main gate. Face partly covered.",
    hm(0, 2): "Person in dark hoodie loitering near main gate.",
    hm(0, 3): "Person in dark hoodie checking the main gate handle.",
    hm(0, 4): "Person in dark hoodie trying to open the main gate.",
    hm(0, 5): "Person in dark hoodie leaves through main gate.",
    hm(0, 9): "Garage closed, no activity.",
    hm(6, 43): "Security guard in uniform patrolling near main gate.",
    hm(6, 44): "Security guard in uniform walking near main gate.",
    hm(6, 50): "White Maruti Swift parked at parking lot.",
    hm(6, 56): "Security guard in uniform walking near main building.",
    hm(9, 2): "Delivery person in orange vest arrives at main gate.",
    hm(9, 3): "White Tata Ace enters through main gate, plate MH12AB3344.",
    hm(9, 8): "White Tata Ace parked at loading dock. Worker in hi-vis vest unloading boxes.",
    hm(9, 9): "Worker in hi-vis vest unloading boxes at loading dock.",
    hm(9, 14): "Worker in hi-vis vest walking near main building.",
    hm(9, 20): "White Maruti Swift parked at parking lot.",
    hm(11, 56): "Blue Ford F150 enters through main gate, plate MH12XY4456.",
    hm(11, 58): "Blue Ford F150 driving toward parking lot.",
    hm(12, 0): "Blue Ford F150 parked at garage.",
    hm(12, 2): "Worker in hi-vis vest loading boxes at garage.",
    hm(12, 4): "Worker in hi-vis vest unloading boxes at loading dock.",
    hm(12, 9): "Security guard in uniform walking near main building.",
    hm(12, 13): "Blue Ford F150 leaves through main gate.",
    hm(14, 58): "Blue Ford F150 enters through main gate.",
    hm(15, 3): "Blue Ford F150 parked at loading dock.",
    hm(15, 8): "Unattended black backpack near parking lot.",
    hm(15, 9): "Unattended black backpack near parking lot.",
    hm(15, 11): "Unattended black backpack near parking lot.",
    hm(15, 12): "Unattended black backpack near parking lot.",
    hm(15, 16): "Security guard in uniform walking near main building.",
    hm(17, 30): "Blue Ford F150 enters through main gate.",
    hm(17, 35): "Stray dog near loading dock.",
    hm(17, 36): "Stray dog walking near loading dock.",
    hm(17, 41): "Blue Ford F150 parked at garage.",
    hm(19, 35): "Security guard in uniform patrolling near main gate.",
    hm(19, 40): "Blue Ford F150 parked at parking lot.",
    hm(19, 46): "Garage door open at garage.",
    hm(19, 52): "Security guard in uniform walking near main building.",
    hm(21, 3): "Security guard in uniform patrolling near main gate.",
    hm(21, 8): "Garage door closed. Blue Ford F150 parked at garage.",
    hm(23, 8): "Person in dark hoodie at rear fence, carrying ladder.",
    hm(23, 9): "Person in dark hoodie at rear fence, carrying ladder.",
    hm(23, 10): "Person in dark hoodie climbing rear fence.",
    hm(23, 12): "Person in dark hoodie running toward storage yard.",
    hm(23, 13): "Person in dark hoodie at storage yard.",
    hm(23, 15): "Person in dark hoodie loading boxes into white van at storage yard.",
    hm(23, 17): "Person in dark hoodie loading boxes into white van at storage yard.",
    hm(23, 22): "Smoke rising from storage yard.",
    hm(23, 25): "Flames visible at storage yard, smoke spreading.",
    hm(23, 29): "Fire truck arrives at main gate.",
    hm(23, 36): "Firefighters near storage yard.",
    hm(23, 41): "Smoke thinning at storage yard.",
    hm(23, 46): "Person in dark hoodie leaves the property over the rear fence.",
}
# the drone drops lower and holds position while it follows a subject
TRACKING = [(1, 5), (hm(23, 8), hm(23, 17)), (hm(23, 22), hm(23, 28))]

# ---------------------------------------------------------------------------------- quiet day
QUIET_MISSIONS = [m for m in MISSIONS if m["name"] in ("Midnight patrol", "Dawn patrol", "Morning patrol", "Midday patrol", "Afternoon patrol", "Evening patrol", "After-hours patrol", "Night patrol")] + [
    _mission("Late patrol", hm(22, 54), hm(23, 20), [(hm(22, 56), "main_gate"), (hm(23, 2), "main_building"), (hm(23, 8), "rear_fence"), (hm(23, 14), "storage_yard")])]
QUIET_FRAMES = {
    hm(6, 43): "Security guard in uniform patrolling near main gate.",
    hm(6, 56): "Security guard in uniform walking near main building.",
    hm(9, 2): "Delivery person in orange vest arrives at main gate.",
    hm(9, 3): "White Tata Ace enters through main gate, plate MH12AB3344.",
    hm(9, 8): "White Tata Ace parked at loading dock. Worker in hi-vis vest unloading boxes.",
    hm(9, 14): "Worker in hi-vis vest walking near main building.",
    hm(9, 20): "White Maruti Swift parked at parking lot.",
    hm(11, 56): "Blue Ford F150 enters through main gate, plate MH12XY4456.",
    hm(12, 0): "Blue Ford F150 parked at garage.",
    hm(12, 4): "Worker in hi-vis vest unloading boxes at loading dock.",
    hm(12, 13): "Blue Ford F150 leaves through main gate.",
    hm(15, 16): "Security guard in uniform walking near main building.",
    hm(17, 35): "White Maruti Swift leaves through main gate.",
    hm(19, 35): "Security guard in uniform patrolling near main gate.",
    hm(19, 52): "Security guard in uniform walking near main building.",
    hm(21, 3): "Security guard in uniform patrolling near main gate.",
    hm(22, 56): "Security guard in uniform patrolling near main gate.",
    hm(23, 8): "Security guard in uniform walking near rear fence.",
}

# ------------------------------------------------------------------------------------ busy day
_COLORS = ["white", "black", "blue", "red", "silver", "grey", "green"]
_VEHICLES = ["Ford F150", "Toyota Hilux", "Tata Ace", "Mahindra Bolero", "Maruti Swift", "Honda Civic", "Toyota Innova", "Hyundai Creta"]
_ROUTINE_ZONES = ["main gate", "parking lot", "garage", "loading dock", "main building"]
_ZONE_IDS = ["main_gate", "parking_lot", "garage", "loading_dock", "main_building", "storage_yard", "rear_fence"]


def _plate(rng):
    return f"MH{rng.randint(10, 49)}{rng.choice('ABCDEFGHJKLMNPRSTUVWXYZ')}{rng.choice('ABCDEFGHJKLMNPRSTUVWXYZ')}{rng.randint(1000, 9999)}"


def _busy(seed):
    rng = random.Random(seed * 31 + 5)
    missions, frames = [], {}
    for start in range(hm(6), hm(22), 60):
        order = _ZONE_IDS[:]
        rng.shuffle(order)
        missions.append(_mission(f"Patrol {fmt_hm(start)}", start, start + 30, [(start + 3 + i * 5, z) for i, z in enumerate(order[:5])]))
    pool = []
    for mi in missions:
        pool += list(range(mi["takeoff"] + 2, mi["land"] - 1))
    for minute in pool:
        if rng.random() > 0.55:
            continue
        if rng.random() < 0.04:
            continue                                   # dropped frame: the camera link hiccupped
        veh = f"{rng.choice(_COLORS).title()} {rng.choice(_VEHICLES)}"
        zone = rng.choice(_ROUTINE_ZONES)
        kind = rng.choices(["park", "enter", "leave", "worker", "guard", "delivery", "dog", "visitor", "empty"],
                           weights=[16, 12, 10, 14, 12, 6, 3, 5, 10])[0]
        frames[minute] = {
            "park": f"{veh} parked at {zone}.",
            "enter": f"{veh} enters through main gate, plate {_plate(rng)}.",
            "leave": f"{veh} leaves through main gate.",
            "worker": f"Worker in hi-vis vest {rng.choice(['walking', 'unloading boxes', 'loading boxes'])} at {zone}.",
            "guard": f"Security guard in uniform {rng.choice(['patrolling', 'walking'])} near {zone}.",
            "delivery": "Delivery person in orange vest arrives at main gate.",
            "dog": f"Stray dog near {zone}.",
            "visitor": f"Visitor in grey jacket walking at {zone}.",
            "empty": f"Patrol over {zone.title()}: no people or vehicles visible.",
        }[kind]
    # two incidents hidden in the noise
    t1 = rng.choice([m for m in pool if hm(19) <= m <= hm(21, 30)])
    t2 = rng.choice([m for m in pool if hm(13) <= m <= hm(16)])
    for i, txt in enumerate(["Person in dark hoodie loitering near rear fence.", "Person in dark hoodie carrying ladder at rear fence.",
                             "Person in dark hoodie climbing rear fence.", "Person in dark hoodie running toward storage yard."]):
        frames[t1 + i] = txt
    for i in range(5):
        frames[t2 + i] = "Unattended black backpack near parking lot."
    tracking = [(t1, t1 + 4)]
    return missions, frames, tracking


def fmt_hm(m):
    return f"{m // 60:02d}:{m % 60:02d}"


# ------------------------------------------------------------------------------------- flying
def _wp_pos(zone_id):
    z = config.ZONE_BY_ID[zone_id]
    return z.x, z.y


def _position(mission, minute):
    """Smoothstep interpolation between waypoints (dock -> wp1 ... wpN -> dock), so the drone
    accelerates and brakes instead of moving at constant speed."""
    pts = [(mission["takeoff"], config.HOME)]
    pts += [(m, _wp_pos(z)) for m, z in mission["wp"]]
    pts.append((mission["land"], config.HOME))
    for (m0, p0), (m1, p1) in zip(pts, pts[1:]):
        if m0 <= minute <= m1:
            f = 0 if m1 == m0 else (minute - m0) / (m1 - m0)
            s = f * f * (3 - 2 * f)
            return (p0[0] + (p1[0] - p0[0]) * s, p0[1] + (p1[1] - p0[1]) * s,
                    math.degrees(math.atan2(p1[0] - p0[0], p1[1] - p0[1])) % 360,
                    math.hypot(p1[0] - p0[0], p1[1] - p0[1]) / max(1, (m1 - m0) * 60) * 1.5 * (1 - abs(2 * f - 1) * 0.6))
    return config.HOME[0], config.HOME[1], 0.0, 0.0


def _fly(missions, frames, seed, tracking=()):
    rng = random.Random(seed)
    ticks, battery = [], 100.0
    in_flight = {m: (i, mi) for i, mi in enumerate(missions) for m in range(mi["takeoff"], mi["land"] + 1)}
    wp_zone = {(i, m): z for i, mi in enumerate(missions) for m, z in mi["wp"]}
    tracking_minutes = {m for a, b in tracking for m in range(a, b + 1)}
    for minute in range(24 * 60):
        wind = max(0.5, 3.2 + 1.6 * math.sin(minute / 17.0) + 0.9 * math.sin(minute / 5.3) + rng.uniform(-0.4, 0.4))
        if minute not in in_flight:
            battery = min(100.0, battery + CHARGE_PER_MIN)
            if minute % 30 == 0 or minute == 24 * 60 - 1:
                ticks.append(dict(minute=minute, text=None, telemetry=dict(
                    x=config.HOME[0], y=config.HOME[1], alt=0.0, speed=0.0, heading=0.0, battery=round(battery, 1),
                    sats=14, link=98.0, wind=round(wind, 1), status="docked", zone="dock_station")))
            continue
        i, mi = in_flight[minute]
        x, y, heading, speed = _position(mi, minute)
        landing, taking_off = minute >= mi["land"], minute == mi["takeoff"]
        last_wp = mi["wp"][-1][0]
        if landing:
            status, alt, x, y, speed = "docked", 0.0, config.HOME[0], config.HOME[1], 0.0
        elif taking_off:
            status, alt, speed = "airborne", 14.0, 3.0
            x, y = config.HOME
        else:
            alt = CRUISE_ALT + 1.5 * math.sin(minute / 3.1) + rng.uniform(-0.6, 0.6)
            at_wp = (i, minute) in wp_zone
            status = "hovering" if at_wp else ("returning" if minute > last_wp else "airborne")
            if status == "returning":
                alt = max(8.0, alt - 6 * (minute - last_wp))
            if minute in tracking_minutes:
                status, alt, speed = "tracking", TRACK_ALT + rng.uniform(-0.8, 0.8), min(speed, rng.uniform(0.0, 0.6))
            elif at_wp:
                speed = rng.uniform(0.0, 0.6)
        if not landing:
            battery = max(3.0, battery - (1.24 + 0.05 * wind + 0.02 * speed))
        sats = 14 + rng.choice([-2, -1, 0, 0, 1])
        link = 96 - math.hypot(x, y) * 0.15 + rng.uniform(-2, 2)
        if not landing:
            x += rng.uniform(-0.6, 0.6)
            y += rng.uniform(-0.6, 0.6)
        zone = config.nearest_zone(x, y, alt) if status != "docked" else "dock_station"
        text = None
        if status != "docked":
            if minute in frames:
                text = frames[minute]
            elif minute in frames_dropped(frames):
                text = None
            else:
                wz = wp_zone.get((i, minute))
                z = config.ZONE_BY_ID.get(wz or zone or "main_gate")
                text = f"Patrol over {z.name}: no people or vehicles visible." if wz else f"In transit near {z.name}: no activity."
        ticks.append(dict(minute=minute, text=text, telemetry=dict(
            x=round(x, 1), y=round(y, 1), alt=round(alt, 1), speed=round(speed, 1), heading=round(heading, 0),
            battery=round(battery, 1), sats=sats, link=round(max(5, min(100, link)), 0), wind=round(wind, 1),
            status=status, zone=zone)))
    return ticks


def frames_dropped(frames):
    return frames.get("__dropped__", ())


def build_day(name="standard", seed=7):
    """Return a list of ticks: {minute, telemetry(dict), text|None}. Deterministic for a given name+seed."""
    if name == "standard":
        return _fly(MISSIONS, FRAMES, seed, TRACKING)
    if name == "quiet":
        return _fly(QUIET_MISSIONS, QUIET_FRAMES, seed)
    if name == "busy":
        missions, frames, tracking = _busy(seed)
        return _fly(missions, frames, seed, tracking)
    raise ValueError(f"unknown scenario {name!r}")


def run_day(session, ticks=None):
    ticks = ticks or build_day()
    for t in ticks:
        session.ingest(t["minute"], text=t["text"], telemetry=t["telemetry"])
    return session
