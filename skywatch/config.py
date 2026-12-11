"""Static configuration: site layout, operating hours and rule thresholds.

Everything a property owner would tune lives here, so the rule engine itself
stays free of magic numbers.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

SITE_NAME = "Northgate Logistics Yard"
SIM_DATE = "2026-12-10"


@dataclass(frozen=True)
class Zone:
    id: str
    name: str
    x: float  # metres, local frame, +y = north
    y: float
    w: float
    h: float
    restricted: bool = False
    boundary: bool = False
    aliases: tuple = ()


ZONES = [
    Zone("main_gate", "Main Gate", 0, -44, 26, 10, boundary=True,
         aliases=("main gate", "front gate", "entrance gate", "entry gate", "gate", "entrance")),
    Zone("parking_lot", "Parking Lot", -52, -24, 44, 26,
         aliases=("parking lot", "parking area", "car park", "parking")),
    Zone("garage", "Garage", 52, -24, 40, 26,
         aliases=("garage", "carport", "car port")),
    Zone("main_building", "Main Building", 0, 4, 44, 28,
         aliases=("main building", "office building", "office", "warehouse")),
    Zone("loading_dock", "Loading Dock", 58, 16, 34, 20,
         aliases=("loading dock", "loading bay", "dock bay")),
    Zone("storage_yard", "Storage Yard", -52, 24, 44, 30, restricted=True,
         aliases=("storage yard", "storage area", "container yard", "yard")),
    Zone("rear_fence", "Rear Fence", 0, 50, 120, 10, restricted=True, boundary=True,
         aliases=("rear fence", "back fence", "north fence", "perimeter fence", "rear boundary",
                  "back wall", "rear wall", "fence", "perimeter")),
    Zone("dock_station", "Drone Dock", -12, 10, 10, 8,
         aliases=("drone dock", "docking station", "dock station", "drone station", "charging dock")),
]
ZONE_BY_ID = {z.id: z for z in ZONES}
HOME = (ZONE_BY_ID["dock_station"].x, ZONE_BY_ID["dock_station"].y)
GEOFENCE = (-85.0, 85.0, -62.0, 62.0)  # x_min, x_max, y_min, y_max

# --- time ----------------------------------------------------------------
BUSINESS = (7 * 60, 19 * 60)


def period(minute: int) -> str:
    """business 07-19, after_hours 19-22 and 05-07, night 22-05."""
    if BUSINESS[0] <= minute < BUSINESS[1]:
        return "business"
    if minute >= 22 * 60 or minute < 5 * 60:
        return "night"
    return "after_hours"


def fmt(minute: int) -> str:
    return f"{int(minute) // 60:02d}:{int(minute) % 60:02d}"


def iso(minute: int) -> str:
    return f"{SIM_DATE}T{fmt(minute)}:00"


_TIME_RE = re.compile(r"^\s*(\d{1,2})(?::(\d{2}))?(?::\d{2})?\s*(am|pm)?\s*$", re.I)


def parse_hhmm(value) -> int:
    """'00:01', '9:05', '3pm', '12' -> minutes since midnight. Raises ValueError."""
    if isinstance(value, (int, float)):
        m = int(value)
    else:
        mt = _TIME_RE.match(str(value))
        if not mt:
            raise ValueError(f"bad time {value!r}; use HH:MM")
        h, mi, ap = int(mt.group(1)), int(mt.group(2) or 0), (mt.group(3) or "").lower()
        if ap == "pm" and h < 12:
            h += 12
        if ap == "am" and h == 12:
            h = 0
        m = h * 60 + mi
    if not 0 <= m < 24 * 60:
        raise ValueError(f"time {value!r} outside 00:00-23:59")
    return m


def nearest_zone(x: float, y: float, alt: float = 30.0, radius: float = 34.0):
    """Which zone is the drone looking at? None if outside every zone."""
    best, best_d = None, 1e9
    for z in ZONES:
        if z.id == "dock_station" and alt > 2:
            continue
        d = math.hypot(x - z.x, y - z.y)
        if d < best_d:
            best, best_d = z, d
    return best.id if best is not None and best_d <= radius else None


# --- thresholds ----------------------------------------------------------
SEVERITIES = ("info", "warning", "high", "critical")
RANK = {s: i for i, s in enumerate(SEVERITIES)}

LOITER_MINUTES = {"business": 8, "after_hours": 3, "night": 2}
UNATTENDED_MINUTES = 3
RUN_GAP_MINUTES = 4          # sightings closer than this belong to one continuous "run"
RETURN_GAP_MINUTES = 30      # gap after which a re-sighting counts as "returned"
ONSITE_RECENT_MINUTES = 10   # how long a person/animal counts as on site after last seen

REPEAT_ENTRY_INFO = 2
REPEAT_ENTRY_WARN = 3

BATTERY_WARN, BATTERY_CRIT = 25.0, 15.0
ALT_MAX, ALT_MIN = 60.0, 5.0
SATS_WARN, SATS_CRIT = 8, 5
LINK_WARN, LINK_CRIT = 40.0, 15.0
WIND_WARN = 12.0

AUTHORIZED_PLATES = {"KA01AB1234": "Security patrol vehicle"}
SUSPICIOUS_TOOLS = {"ladder", "crowbar", "bolt cutters", "wire cutters", "sledgehammer", "rope"}
