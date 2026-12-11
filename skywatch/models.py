"""Plain data containers shared across the pipeline."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Optional


@dataclass
class Telemetry:
    minute: int
    x: float = 0.0
    y: float = 0.0
    alt: float = 0.0
    speed: float = 0.0
    heading: float = 0.0
    battery: float = 100.0
    sats: int = 14
    link: float = 95.0
    wind: float = 3.0
    status: str = "airborne"   # docked | airborne | hovering | returning
    zone: Optional[str] = None
    id: int = 0

    def to_dict(self):
        return asdict(self)


@dataclass
class Detection:
    kind: str                  # person | vehicle | animal | hazard | object
    type: str                  # truck, car, person, fire, unattended_object ...
    label: str
    zone: Optional[str] = None
    color: Optional[str] = None
    make: Optional[str] = None
    model: Optional[str] = None
    plate: Optional[str] = None
    role: str = "unknown"      # person: guard|staff|delivery|visitor|suspect|emergency|unknown; vehicle: authorized|emergency|unknown
    descriptor: Optional[str] = None
    garments: tuple = ()
    attrs: list = field(default_factory=list)
    activity: Optional[str] = None
    activities: list = field(default_factory=list)
    count: int = 1
    text: str = ""
    entity_id: Optional[str] = None

    def to_dict(self):
        d = asdict(self)
        d["garments"] = list(self.garments)
        return d


@dataclass
class Run:
    """A continuous stretch of sightings of one entity in one zone."""
    zone: str
    start: int
    last: int
    frame_ids: list = field(default_factory=list)
    activities: set = field(default_factory=set)
    attrs: set = field(default_factory=set)
    index: int = 0

    @property
    def dwell(self) -> int:
        return self.last - self.start


@dataclass
class Entity:
    id: str
    kind: str
    type: str
    label: str
    color: Optional[str] = None
    make: Optional[str] = None
    model: Optional[str] = None
    plate: Optional[str] = None
    role: str = "unknown"
    garments: tuple = ()
    count: int = 1
    x: float = 0.0            # position on the site plan (metres), kept inside its zone
    y: float = 0.0
    attrs: set = field(default_factory=set)
    first_seen: int = 0
    last_seen: int = 0
    sightings: int = 0
    entries: int = 0
    exits: int = 0
    last_entry: int = -999
    status: str = "unknown"    # on_site | off_site | unknown
    zone: Optional[str] = None
    zones: list = field(default_factory=list)
    run: Optional[Run] = None
    runs_count: int = 0
    max_alert_rank: int = -1
    notes: list = field(default_factory=list)

    def to_dict(self):
        return {
            "id": self.id, "kind": self.kind, "type": self.type, "label": self.label,
            "color": self.color, "make": self.make, "model": self.model, "plate": self.plate,
            "role": self.role, "first_seen": self.first_seen, "last_seen": self.last_seen,
            "sightings": self.sightings, "entries": self.entries, "exits": self.exits,
            "status": self.status, "zone": self.zone, "zones": list(self.zones),
            "attrs": sorted(self.attrs), "notes": list(self.notes), "x": round(self.x, 1), "y": round(self.y, 1),
        }


@dataclass
class Event:
    type: str                  # spotted | entered | exited | activity
    entity: Entity
    det: Detection
    minute: int
    frame_id: int
    zone: str
    run: Optional[Run] = None
    first: bool = False        # first time this entity is ever seen
    returned: bool = False     # re-sighted after a long gap
    activity: Optional[str] = None
    via: Optional[str] = None


@dataclass
class AlertDraft:
    rule_id: str
    severity: str
    category: str              # security | safety | drone
    title: str
    message: str
    zone: Optional[str] = None
    entity_id: Optional[str] = None
    recommendation: str = ""
    family: str = ""           # alerts in one family escalate instead of repeating
    detail: str = ""           # extra context shown under the headline
    signature: frozenset = field(default_factory=frozenset)   # reason codes; new codes re-open a family
    evidence: list = field(default_factory=list)
