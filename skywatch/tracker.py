"""Context memory: resolves detections to persistent entities across frames.

This is what lets the agent say "the blue Ford F150 has entered twice today" or
"the person in the dark hoodie is back": identity, entries/exits, zone runs and
dwell time are all kept here, not recomputed from raw frames.
"""
from __future__ import annotations

import math
import re
import zlib

from . import config
from .models import Detection, Entity, Event, Run

NOTABLE = {"loitering", "tampering", "climbing", "running", "loading", "down", "photographing"}
_PROPERTY_WORDS = re.compile(r"\b(?:property|premises|site|compound|facility)\b")


class Tracker:
    def __init__(self):
        self.entities: dict[str, Entity] = {}
        self._seq = 0

    # ------------------------------------------------------------------ resolve
    def _compatible(self, e: Entity, d: Detection, minute: int) -> bool:
        if e.kind != d.kind or e.type != d.type and d.kind != "vehicle":
            return False
        if d.kind == "vehicle":
            if e.type != d.type and "vehicle" not in (e.type, d.type):
                return False
            if e.plate and d.plate:
                return e.plate == d.plate
            if e.color and d.color and e.color != d.color:
                return False
            if e.make and d.make and e.make != d.make:
                return False
            if e.model and d.model and e.model != d.model:
                return False
            return True            # plate-less, attribute-compatible -> same vehicle
        if d.kind == "person":
            if (d.count > 1) != (e.count > 1):
                return False
            if d.role == "unknown" and e.role not in ("unknown", "suspect", "visitor"):
                return False       # a generic "person" is not an established guard / worker / responder
            if e.role != d.role and "unknown" not in (e.role, d.role) and not (
                    {e.role, d.role} <= {"unknown", "suspect", "visitor"}):
                return False
            if e.garments and d.garments:
                return bool(set(e.garments) & set(d.garments))
            if d.count > 1:
                return e.label == d.label
            return minute - e.last_seen <= 15
        if d.kind == "animal":
            return e.type == d.type
        if d.kind in ("hazard", "object"):
            return e.label == d.label and e.zone == d.zone
        return False

    def _resolve(self, d: Detection, minute: int):
        best, best_rank = None, -1
        for e in self.entities.values():
            if not self._compatible(e, d, minute):
                continue
            rank = (2 if (d.plate and e.plate == d.plate) else 0) + \
                   (1 if (d.make and e.make == d.make) else 0) + \
                   (1 if (d.color and e.color == d.color) else 0) + \
                   (e.last_seen / 10000.0)
            if rank > best_rank:
                best, best_rank = e, rank
        if best is not None:
            return best, False
        self._seq += 1
        e = Entity(id=f"E{self._seq}", kind=d.kind, type=d.type, label=d.label, color=d.color,
                   make=d.make, model=d.model, plate=d.plate, role=d.role, garments=d.garments, count=d.count,
                   first_seen=minute, last_seen=minute, zone=d.zone)
        self.entities[e.id] = e
        return e, True

    # ------------------------------------------------------------------- update
    def update(self, frame_id: int, minute: int, detections: list) -> list:
        events: list[Event] = []
        for d in detections:
            e, is_new = self._resolve(d, minute)
            d.entity_id = e.id
            zone = d.zone or e.zone or "unknown"
            # enrich identity with anything newly learned
            e.plate = e.plate or d.plate
            e.make = e.make or d.make
            e.model = e.model or d.model
            e.color = e.color or d.color
            if d.role not in ("unknown", "authorized") or e.role == "unknown":
                if e.role == "unknown" or d.role in ("guard", "emergency", "staff", "delivery", "suspect"):
                    e.role = d.role if d.role != "unknown" else e.role
            if d.role == "authorized":
                e.role = "authorized"
            if len(d.label) > len(e.label) and d.kind in ("vehicle", "person") and d.count == 1:
                e.label = d.label
            e.garments = tuple(sorted(set(e.garments) | set(d.garments)))
            for a in d.attrs:
                e.attrs.add(a)

            prev_last = e.last_seen
            returned = (not is_new) and (minute - prev_last >= config.RETURN_GAP_MINUTES)
            acts = set(d.activities)

            # ---- run bookkeeping (continuous stretch in one zone)
            new_run = (e.run is None or e.run.zone != zone or minute - e.run.last > config.RUN_GAP_MINUTES)
            if new_run:
                e.runs_count += 1
                e.run = Run(zone=zone, start=minute, last=minute, index=e.runs_count)
            e.run.last = minute
            e.run.frame_ids.append(frame_id)
            if len(e.run.frame_ids) > 40:
                e.run.frame_ids = e.run.frame_ids[-40:]
            prev_acts = set(e.run.activities)
            e.run.activities |= acts
            e.run.attrs |= set(d.attrs)

            self._place(e, zone, minute)
            e.last_seen = minute
            e.sightings += 1
            if zone != e.zone or not e.zones:
                if zone not in e.zones[-1:]:
                    e.zones.append(zone)
            e.zone = zone
            if e.status == "unknown":
                e.status = "on_site"

            if new_run:
                events.append(Event("spotted", e, d, minute, frame_id, zone, e.run, first=is_new,
                                    returned=returned, activity=d.activity))
            elif d.activity in NOTABLE and d.activity not in prev_acts:
                events.append(Event("activity", e, d, minute, frame_id, zone, e.run, activity=d.activity))

            # ---- property entry / exit
            boundary = config.ZONE_BY_ID.get(zone) and config.ZONE_BY_ID[zone].boundary
            property_text = bool(_PROPERTY_WORDS.search(d.text.lower()))
            if "entering" in acts and (boundary or property_text) and minute - e.last_entry > 3:
                e.entries += 1
                e.last_entry = minute
                e.status = "on_site"
                events.append(Event("entered", e, d, minute, frame_id, zone, e.run, via=zone))
            elif "climbing" in acts and boundary and e.status != "on_site_confirmed" and minute - e.last_entry > 3 \
                    and e.kind == "person" and zone == "rear_fence":
                e.entries += 1
                e.last_entry = minute
                e.status = "on_site"
                events.append(Event("entered", e, d, minute, frame_id, zone, e.run, via="climbing"))
            if "exiting" in acts and (boundary or property_text):
                e.exits += 1
                e.status = "off_site"
                events.append(Event("exited", e, d, minute, frame_id, zone, e.run, via=zone))
        return events

    @staticmethod
    def _place(e, zone_id, minute):
        """Stable spot inside the zone for this entity, with a gentle wander while it is moving about.
        Deterministic (hash of id + zone + run), so replays look identical."""
        z = config.ZONE_BY_ID.get(zone_id)
        if z is None:
            return
        h = zlib.crc32(f"{e.id}:{zone_id}:{e.run.index if e.run else 0}".encode())
        bx = ((h & 0xFFFF) / 65535 - 0.5) * z.w * 0.6
        by = (((h >> 16) & 0xFFFF) / 65535 - 0.5) * z.h * 0.55
        parked = e.kind == "vehicle" and "parked" in (e.run.activities if e.run else ())
        still = parked or e.kind == "hazard" or e.kind == "object"
        wx = 0.0 if still else 1.6 * math.sin(minute * 0.83 + (h % 97))
        wy = 0.0 if still else 0.9 * math.cos(minute * 0.61 + (h % 53))
        e.x, e.y = z.x + bx + wx, z.y + by + wy

    def snapshot(self):
        return [e.to_dict() for e in self.entities.values()]
