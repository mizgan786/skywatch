"""Ingestion pipeline: one tick = telemetry sample + optional frame description.

telemetry ──┐
            ├─> detector ─> tracker (context) ─> rule engine ─> alerts ─┐
frame text ─┘                          │                               ├─> SQLite index ─> agent / dashboard
                                       └─> activity log ───────────────┘
"""
from __future__ import annotations

import threading

from . import config, detector, ontology as O
from .config import RANK, fmt
from .models import Telemetry
from .rules import Ctx, RuleEngine
from .store import Store
from .tracker import Tracker

ACTIVITY_PHRASE = {
    "loitering": "loitering", "tampering": "tampering with an entry point", "climbing": "climbing",
    "running": "running", "loading": "loading", "down": "lying on the ground", "photographing": "filming the site",
}


class Session:
    """All state for one monitored day. Thread-safe at the tick level."""

    def __init__(self):
        self.store = Store()
        self.tracker = Tracker()
        self.rules = RuleEngine()
        self.lock = threading.RLock()
        self.flight = 0
        self.last_tel = None
        self.last_minute = -1
        self.last_status = "docked"
        self.alert_cb = None
        self.errors = 0

    # ------------------------------------------------------------------
    def ingest(self, minute, text=None, telemetry=None, location=None):
        """Process one tick. Returns {frame_id, detections, logs, alerts}."""
        with self.lock:
            minute = int(minute)
            tel = self._telemetry(minute, telemetry, location)
            res = {"minute": minute, "time": fmt(minute), "frame_id": None, "detections": [], "logs": [], "alerts": []}
            zone_hint = tel.zone if tel else (O.zone_from_location(location) if location else None)
            if tel is not None:
                if self.last_status == "docked" and tel.status != "docked":
                    self.flight += 1
                self.last_status = tel.status
                self.store.add_telemetry(tel)
                self.last_tel = tel
            frame_id, dets, events = None, [], []
            if text and text.strip():
                text = text.strip()[:600]
                try:
                    dets = detector.detect(text, default_zone=zone_hint)
                except Exception as exc:        # a malformed caption must never stop the patrol
                    dets, res["error"] = [], f"could not analyse frame: {type(exc).__name__}"
                    self.errors += 1
                events = self.tracker.update(0, minute, dets)  # frame id patched below
                frame_id = self.store.add_frame(minute, text.strip(), zone_hint, tel, dets)
                self._patch_frame_ids(events, frame_id)
                for ev in events:
                    ev.frame_id = frame_id
                    log = self._log_line(ev)
                    if log:
                        lid = self.store.add_log(minute, frame_id, ev.entity, ev.type, ev.zone, log)
                        res["logs"].append({"id": lid, "minute": minute, "text": log, "event": ev.type,
                                            "entity_id": ev.entity.id, "kind": ev.entity.kind,
                                            "zone": ev.zone, "frame_id": frame_id})
                res["frame_id"] = frame_id
                res["detections"] = [d.to_dict() for d in dets]
            ctx = Ctx(frame_id=frame_id or 0, minute=minute, period=config.period(minute), telemetry=tel,
                      detections=dets, events=events, tracker=self.tracker, flight=self.flight)
            for draft in self.rules.evaluate(ctx):
                aid = self.store.add_alert(minute, frame_id, draft)
                e = self.tracker.entities.get(draft.entity_id) if draft.entity_id else None
                if e is not None:
                    e.max_alert_rank = max(e.max_alert_rank, RANK[draft.severity])
                    if RANK[draft.severity] >= RANK["high"] and len(e.notes) < 3:
                        e.notes.append(f"{draft.title.lower()} at {fmt(minute)}")
                payload = {"id": aid, "minute": minute, "ts": config.iso(minute), "time": fmt(minute),
                           "frame_id": frame_id, **draft.__dict__}
                payload["signature"] = sorted(draft.signature)
                res["alerts"].append(payload)
                if self.alert_cb:
                    try:
                        self.alert_cb(payload)
                    except Exception:
                        pass
            self.last_minute = max(self.last_minute, minute)
            return res

    # ------------------------------------------------------------------
    def _telemetry(self, minute, tel, location):
        if tel is None and location is None:
            return None
        if isinstance(tel, dict):
            known = {k: v for k, v in tel.items() if k in Telemetry.__dataclass_fields__ and k != "id"}
            known["minute"] = minute
            tel = Telemetry(**known)
        if tel is None:
            zid = O.zone_from_location(location)
            z = config.ZONE_BY_ID.get(zid) if zid else None
            tel = Telemetry(minute=minute, x=z.x if z else 0, y=z.y if z else 0, alt=30.0, status="hovering",
                            zone=zid)
        tel.minute = minute
        if tel.zone is None:
            tel.zone = config.nearest_zone(tel.x, tel.y, tel.alt) if tel.status != "docked" else "dock_station"
        return tel

    def _patch_frame_ids(self, events, frame_id):
        for ev in events:
            if ev.run is not None:
                ev.run.frame_ids = [frame_id if f == 0 else f for f in ev.run.frame_ids]
        for e in self.tracker.entities.values():
            if e.run is not None:
                e.run.frame_ids = [frame_id if f == 0 else f for f in e.run.frame_ids]

    def _log_line(self, ev):
        e, zone, when = ev.entity, config.ZONE_BY_ID.get(ev.zone), fmt(ev.minute)
        where = zone.name.lower() if zone else "the property"
        label = e.label
        if ev.type == "entered":
            via = "climbing over the rear fence" if ev.via == "climbing" else f"through the {where}"
            return f"{label} entered the property {via}, {when}."
        if ev.type == "exited":
            return f"{label} left the property via the {where}, {when}."
        if ev.type == "activity":
            return f"{label} seen {ACTIVITY_PHRASE.get(ev.activity, ev.activity)} at {where}, {when}."
        if e.kind in ("hazard", "object"):
            return (f"{label} at {where}, {when}." if e.type == "open_entry"
                    else f"{label} detected at {where}, {when}.")
        # spotted
        extra = ""
        if ev.det.plate:
            extra = f" (plate {ev.det.plate})"
        act = ev.det.activity
        if ev.returned:
            return f"{label} spotted again at {where}, {when}{extra}."
        if act in ACTIVITY_PHRASE:
            return f"{label} spotted {ACTIVITY_PHRASE[act]} at {where}, {when}{extra}."
        return f"{label} spotted at {where}, {when}{extra}."

    # ------------------------------------------------------------------
    def reset(self):
        self.__init__()
