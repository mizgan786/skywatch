"""Alert rules.

Design choices worth knowing about:
* Rules are stateless functions of (detections, entity memory, telemetry, time of
  day). All memory lives in the tracker, so rules are easy to test.
* One entity gets ONE alert per frame that lists every reason. An alert family
  (entity + zone run) only re-fires when severity rises or a new reason appears,
  so a person loitering for 10 minutes yields one alert plus escalations, not ten.
* Severity depends on context: the same loitering is a warning at noon and high
  at midnight; in a restricted zone it goes up one more level.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import config
from .config import RANK, SEVERITIES, fmt
from .models import AlertDraft

CATALOG = [
    dict(id="SEC-01", name="Loitering", category="security", severity="warning to critical",
         description="Unrecognised person lingers in a zone: explicit loitering, or dwell above 8 min by day, 3 min after hours, 2 min at night. +1 level in restricted zones."),
    dict(id="SEC-02", name="After-hours presence", category="security", severity="warning to high",
         description="Person who is not a guard, or not an expected role for the hour, seen on site outside 07:00-19:00."),
    dict(id="SEC-03", name="Restricted-zone intrusion", category="security", severity="high to critical",
         description="Unauthorised person or vehicle in the storage yard or at the rear fence. Critical at night."),
    dict(id="SEC-04", name="Perimeter breach / tampering", category="security", severity="high to critical",
         description="Climbing, forcing, cutting, or trying gates and doors; damaged fence; forced entry."),
    dict(id="SEC-05", name="After-hours vehicle", category="security", severity="warning to high",
         description="Vehicle that is not on the plate allowlist on site after hours."),
    dict(id="SEC-06", name="Repeat visits", category="security", severity="info to warning",
         description="Same unlisted vehicle enters twice (info) or three or more times (warning) in a day."),
    dict(id="SEC-07", name="Unattended object", category="security", severity="warning to high",
         description="Bag or package with no one near it; escalates after 3 minutes or after hours."),
    dict(id="SEC-08", name="Suspicious tools or behaviour", category="security", severity="high to critical",
         description="Ladder, crowbar, bolt cutters; filming the site; face covered after hours."),
    dict(id="SEC-09", name="After-hours loading", category="security", severity="high to critical",
         description="Unrecognised people loading goods or vehicles outside business hours (possible theft)."),
    dict(id="SEC-10", name="Returning flagged entity", category="security", severity="critical",
         description="Someone flagged high or critical earlier is seen again after a long gap."),
    dict(id="SAF-01", name="Fire or smoke", category="safety", severity="high to critical",
         description="Flames are critical, smoke is high."),
    dict(id="SAF-02", name="Person down", category="safety", severity="critical",
         description="Person lying on the ground, collapsed or injured."),
    dict(id="SAF-03", name="Hazard", category="safety", severity="warning to critical",
         description="Weapon (critical), collision (high), spill or leak (warning)."),
    dict(id="SAF-04", name="Open entry point", category="safety", severity="warning to high",
         description="Garage door, gate or door left open after hours."),
    dict(id="SAF-05", name="Animal on site", category="safety", severity="info",
         description="Dog, monkey and other animals near buildings."),
    dict(id="SAF-06", name="Emergency responders", category="safety", severity="info",
         description="Fire truck, ambulance or police on site."),
    dict(id="DRN-01", name="Battery", category="drone", severity="warning, critical",
         description="Below 25% warning, below 15% critical."),
    dict(id="DRN-02", name="Geofence", category="drone", severity="critical",
         description="Drone position leaves the property geofence."),
    dict(id="DRN-03", name="Altitude", category="drone", severity="warning",
         description="Above 60 m, or below 5 m while flying."),
    dict(id="DRN-04", name="GPS", category="drone", severity="warning, high",
         description="Fewer than 8 satellites is a warning, fewer than 5 is high."),
    dict(id="DRN-05", name="Link quality", category="drone", severity="warning, high",
         description="Below 40% warning, below 15% high."),
    dict(id="DRN-06", name="Wind", category="drone", severity="warning",
         description="Wind above 12 m/s."),
]

RECS = {
    "SEC-01": "Send a guard to {zone}. Keep the drone hovering over the subject and review the last frames.",
    "SEC-02": "Check whether this person is expected. If not, send a guard to {zone}.",
    "SEC-03": "Treat as an intrusion: alert the guard, check access logs and keep the drone tracking.",
    "SEC-04": "Call security and the police now and do not approach alone. Keep the drone tracking until responders arrive.",
    "SEC-05": "Check the visitor and vehicle schedule. If unexpected, send a guard and record the plate.",
    "SEC-06": "Check delivery records for repeat visits and ask the gate to verify driver and cargo.",
    "SEC-07": "Send a guard to inspect the item. Keep people clear if it cannot be identified.",
    "SEC-08": "Escalate to a guard now: these signs point to a break-in attempt.",
    "SEC-09": "Possible theft: dispatch a guard, record the vehicle and check stock records.",
    "SEC-10": "Escalate immediately: this person was flagged earlier. Share the earlier footage with the police.",
    "SAF-01": "Call the fire brigade now, evacuate the area and keep the drone over the fire for responders.",
    "SAF-01s": "Send staff to check the source and be ready to call the fire brigade.",
    "SAF-02": "Send first aid and call emergency services immediately.",
    "SAF-03": "Send maintenance or security to check and cordon the area.",
    "SAF-03w": "Do not approach. Call the police and lock down the area.",
    "SAF-04": "Send a guard to secure the {thing}.",
    "SAF-05": "No action needed unless the animal is near people or stock.",
    "SAF-06": "Guide responders to the incident location; the drone can provide a live view.",
    "DRN-01": "Return the drone to the dock now; the next mission can resume after charging.",
    "DRN-02": "Command the drone back inside the geofence and check wind and GPS.",
    "DRN-03": "Bring the drone back to patrol altitude.",
    "DRN-04": "Hold position or return home; positioning may be unreliable.",
    "DRN-05": "Return to dock if the link does not recover.",
    "DRN-06": "Consider landing: wind is above the safe limit.",
}


def zname(zid):
    z = config.ZONE_BY_ID.get(zid)
    return z.name.lower() if z else "unknown area"


def bump(sev, n=1):
    return SEVERITIES[min(len(SEVERITIES) - 1, RANK[sev] + n)]


@dataclass
class Ctx:
    frame_id: int
    minute: int
    period: str
    telemetry: object
    detections: list
    events: list
    tracker: object
    state: dict = field(default_factory=dict)
    flight: int = 0


@dataclass
class Reason:
    code: str
    sev: str
    rule: str
    phrase: str
    detail: str = ""


class RuleEngine:
    def __init__(self):
        self.fired: dict = {}
        self.state: dict = {}

    # ------------------------------------------------------------------
    def evaluate(self, ctx: Ctx) -> list:
        ctx.state = self.state
        drafts = []
        drafts += telemetry_rules(ctx)
        seen_entities = set()
        for d in ctx.detections:
            e = ctx.tracker.entities.get(d.entity_id)
            if e is None or (e.id, d.zone) in seen_entities:
                continue
            seen_entities.add((e.id, d.zone))
            if d.kind == "person":
                drafts += person_alert(ctx, d, e)
            elif d.kind == "vehicle":
                drafts += vehicle_alerts(ctx, d, e)
            elif d.kind == "animal":
                drafts += animal_alert(ctx, d, e)
            elif d.kind == "hazard":
                drafts += hazard_alert(ctx, d, e)
        out = []
        best = {}
        for dr in drafts:
            fam = dr.family or f"{dr.rule_id}:{dr.entity_id}:{dr.zone}"
            dr.family = fam
            if fam not in best or RANK[dr.severity] > RANK[best[fam].severity]:
                best[fam] = dr
        for fam, dr in best.items():
            rank = RANK[dr.severity]
            prev = self.fired.get(fam)
            if prev is not None:
                prank, psig = prev
                new_reason = bool(dr.signature - psig)
                if rank < prank or (rank == prank and not new_reason):
                    self.fired[fam] = (max(prank, rank), psig | dr.signature)
                    continue
                if rank <= prank and not new_reason:
                    continue
            sig = (prev[1] if prev else frozenset()) | dr.signature
            self.fired[fam] = (max(rank, prev[0] if prev else -1), sig)
            out.append(dr)
        return out


# ---------------------------------------------------------------------------
def _rec(rule, **kw):
    return RECS.get(rule, "").format(**kw)


def _trusted(role, p):
    return role in ("guard", "emergency") or (role in ("staff", "delivery") and p == "business")


def _authorized_person(role, zone, p):
    z = config.ZONE_BY_ID.get(zone)
    restricted = bool(z and z.restricted)
    if role in ("guard", "emergency"):
        return True
    if role == "staff":
        return p == "business"
    if role in ("delivery", "visitor", "unknown"):
        return p == "business" and not restricted
    return False


def person_alert(ctx, d, e):
    p, minute = ctx.period, ctx.minute
    run = e.run
    zid = d.zone or e.zone
    zone = config.ZONE_BY_ID.get(zid)
    role = e.role
    acts = set(run.activities) | set(d.activities) if run else set(d.activities)
    attrs = set(e.attrs) | set(d.attrs)
    run_attrs = (set(run.attrs) if run else set()) | set(d.attrs)   # tools count only where they were seen
    reasons: list[Reason] = []
    trusted = _trusted(role, p)

    if "down" in acts:
        reasons.append(Reason("down", "critical", "SAF-02", "down", "possible medical emergency"))
    if not trusted:
        if "climbing" in acts:
            reasons.append(Reason("climb", "critical", "SEC-04", "climbing", "possible perimeter breach"))
        if "tampering" in acts:
            reasons.append(Reason("tamper", "critical" if p != "business" else "high", "SEC-04",
                                  "tampering with an entry point", "forcing or testing gate, door or lock"))
        tools = sorted(a[5:] for a in run_attrs if a.startswith("tool:") and a[5:] in config.SUSPICIOUS_TOOLS)
        if tools:
            sev = "critical" if (zone and zone.boundary) or p == "night" else "high"
            reasons.append(Reason("tool", sev, "SEC-08", f"carrying {tools[0]}", "tool associated with break-ins"))
        if "photographing" in acts and p != "business":
            reasons.append(Reason("photo", "high", "SEC-08", "filming the site", "possible reconnaissance"))
        if "loading" in acts and p != "business" and role != "guard":
            known = role in ("staff", "delivery")
            sev = ("high" if p == "night" else "warning") if known else ("critical" if p == "night" else "high")
            reasons.append(Reason("loading", sev, "SEC-09", "loading goods",
                                  "recognised role loading outside business hours" if known
                                  else "unrecognised people loading outside business hours"))
        if zone and zone.restricted and not _authorized_person(role, zid, p):
            reasons.append(Reason("restricted", "critical" if p == "night" else "high", "SEC-03",
                                  "in a restricted area", f"{zone.name} is restricted"))
        # loitering
        explicit = "loitering" in acts
        thr = config.LOITER_MINUTES[p]
        dwell = run.dwell if run else 0
        by_dwell = dwell >= thr and (role in ("unknown", "suspect", "visitor") or p != "business")
        if explicit or by_dwell:
            sev = {"business": "warning", "after_hours": "high", "night": "high"}[p]
            if zone and zone.restricted:
                sev = bump(sev)
            reasons.append(Reason("loiter", sev, "SEC-01", "loitering",
                                  f"in the same area for {dwell} min" if dwell >= 1 else ""))
            if by_dwell and not explicit:
                reasons[-1].code = "loiter_dwell"
        # presence
        if not _authorized_person(role, zid, p) and p != "business":
            sev = "high" if ("face_covered" in attrs or role == "suspect") else "warning"
            who = "on site after hours" if p == "after_hours" else "on site at night"
            reasons.append(Reason("presence", sev, "SEC-02", who,
                                  "face covered" if "face_covered" in attrs else ""))
        elif role == "suspect" and p == "business":
            reasons.append(Reason("presence", "high", "SEC-02", "flagged as a suspect", ""))
        # returned
        for ev in ctx.events:
            distinctive = role in ("unknown", "suspect", "visitor") and (
                bool(e.garments) or "face_covered" in attrs or role == "suspect")
            if (distinctive and ev.type == "spotted" and ev.returned and ev.entity.id == e.id
                    and e.max_alert_rank >= RANK["high"]):
                earlier = e.notes[0] if e.notes else "flagged earlier"
                reasons.append(Reason("returned", "critical", "SEC-10", "returned after an earlier alert",
                                      f"earlier: {earlier}"))
    elif role == "emergency":
        reasons.append(Reason("responder", "info", "SAF-06", "on site", "emergency responder"))

    if not reasons:
        return []
    primary = max(reasons, key=lambda r: (RANK[r.sev], -_PRIORITY.index(r.rule) if r.rule in _PRIORITY else 0))
    others = [r for r in reasons if r is not primary]
    when = fmt(minute)
    where = zone.name.lower() if zone else "the property"
    msg = f"{e.label} {primary.phrase} at {where}, {when}."
    detail_bits = []
    if primary.detail:
        detail_bits.append(primary.detail)
    for r in others:
        if r.rule != primary.rule or r.code != primary.code:
            bit = r.phrase if not r.detail else f"{r.phrase} ({r.detail})"
            if bit not in detail_bits:
                detail_bits.append(bit)
    if p != "business":
        detail_bits.append("night-time" if p == "night" else "after hours")
    detail = "; ".join(b for b in detail_bits if b)
    evidence = list(run.frame_ids[-8:]) if run else [ctx.frame_id]
    rule_id = primary.rule
    return [AlertDraft(
        rule_id=rule_id, severity=primary.sev, category="safety" if rule_id.startswith("SAF") else "security",
        title=f"{_TITLES.get(rule_id, 'Alert')}", message=msg, zone=zid, entity_id=e.id,
        recommendation=_rec(rule_id, zone=where), family=f"{e.id}:run{run.index if run else 0}",
        detail=detail, signature=frozenset(r.code for r in reasons), evidence=evidence)]


_PRIORITY = ["SAF-02", "SEC-10", "SEC-04", "SEC-08", "SEC-09", "SEC-03", "SEC-01", "SEC-02"]
_TITLES = {c["id"]: c["name"] for c in CATALOG}


# ---------------------------------------------------------------------------
def vehicle_alerts(ctx, d, e):
    p, minute = ctx.period, ctx.minute
    zid = d.zone or e.zone
    zone = config.ZONE_BY_ID.get(zid)
    where = zone.name.lower() if zone else "the property"
    when = fmt(minute)
    run = e.run
    out = []
    if e.role == "emergency":
        return [AlertDraft("SAF-06", "info", "safety", "Emergency responders",
                           f"{e.label} on site at {where}, {when}.", zid, e.id,
                           _rec("SAF-06"), family=f"{e.id}:run{run.index}",
                           evidence=list(run.frame_ids[-8:]))]
    if e.role == "authorized" or (e.plate and e.plate in config.AUTHORIZED_PLATES):
        return []
    reasons = []
    if zone and zone.restricted:
        reasons.append(Reason("restricted", "critical" if p == "night" else "high", "SEC-03",
                              "in a restricted area", f"{zone.name} is restricted"))
    if p != "business":
        reasons.append(Reason("presence", "high" if p == "night" else "warning", "SEC-05",
                              "on site at night" if p == "night" else "on site after hours",
                              "plate not on allowlist" if not e.plate or e.plate not in config.AUTHORIZED_PLATES else ""))
    if reasons:
        primary = max(reasons, key=lambda r: RANK[r.sev])
        detail = "; ".join([primary.detail] + [r.phrase for r in reasons if r is not primary]
                           + (["night-time" if p == "night" else "after hours"] if p != "business" else []))
        out.append(AlertDraft(primary.rule, primary.sev, "security", _TITLES[primary.rule],
                              f"{e.label} {primary.phrase} at {where}, {when}.", zid, e.id,
                              _rec(primary.rule), family=f"{e.id}:veh:{p}", detail=detail.strip("; "),
                              signature=frozenset(r.code for r in reasons), evidence=list(run.frame_ids[-8:])))
    # repeat visits (entity-level family, not per run)
    entered_now = any(ev.type == "entered" and ev.entity.id == e.id for ev in ctx.events)
    if entered_now and e.entries >= config.REPEAT_ENTRY_INFO:
        n = e.entries
        sev = "info" if n < config.REPEAT_ENTRY_WARN else ("high" if p != "business" else "warning")
        times = "twice" if n == 2 else f"{n} times"
        out.append(AlertDraft("SEC-06", sev, "security", "Repeat visits",
                              f"{e.label} has entered {times} today, latest at {fmt(e.last_entry)}.", zid, e.id,
                              _rec("SEC-06"), family=f"{e.id}:visits",
                              detail="plate not on allowlist" + (f" ({e.plate})" if e.plate else ""),
                              signature=frozenset({f"entry{n}"}), evidence=list(run.frame_ids[-8:])))
    return out


def animal_alert(ctx, d, e):
    run = e.run
    zid = d.zone or e.zone
    return [AlertDraft("SAF-05", "info", "safety", "Animal on site",
                       f"{e.label} on site at {zname(zid)}, {fmt(ctx.minute)}.", zid, e.id,
                       _rec("SAF-05"), family=f"{e.id}:run{run.index}", evidence=list(run.frame_ids[-8:]))]


def hazard_alert(ctx, d, e):
    p, minute = ctx.period, ctx.minute
    run = e.run
    zid = d.zone or e.zone
    where = zname(zid)
    when = fmt(minute)
    fam = f"{e.id}:run{run.index}"
    ev = list(run.frame_ids[-8:])
    t = d.type
    zone = config.ZONE_BY_ID.get(zid)
    if t == "fire":
        return [AlertDraft("SAF-01", "critical", "safety", "Fire", f"Fire detected at {where}, {when}.", zid, e.id,
                           _rec("SAF-01"), family=f"fire:{zid}", evidence=ev, signature=frozenset({"fire"}))]
    if t == "smoke":
        return [AlertDraft("SAF-01", "high", "safety", "Smoke", f"Smoke detected at {where}, {when}.", zid, e.id,
                           _rec("SAF-01s"), family=f"fire:{zid}", evidence=ev, signature=frozenset({"smoke"}))]
    if t == "weapon":
        return [AlertDraft("SAF-03", "critical", "safety", "Weapon", f"Possible weapon seen at {where}, {when}.",
                           zid, e.id, _rec("SAF-03w"), family=fam, evidence=ev)]
    if t in ("fence_damage", "forced_entry"):
        sev = "critical" if p != "business" else "high"
        return [AlertDraft("SEC-04", sev, "security", "Perimeter breach",
                           f"{d.label} at {where}, {when}.", zid, e.id, _rec("SEC-04"), family=fam, evidence=ev)]
    if t == "open_entry":
        if p == "business":
            return []
        thing = d.label.replace(" open", "").lower()
        return [AlertDraft("SAF-04", "high" if p == "night" else "warning", "safety", "Open entry point",
                           f"{d.label} at {where}, {when}.", zid, e.id, _rec("SAF-04", thing=thing),
                           family=fam, detail="night-time" if p == "night" else "after hours", evidence=ev)]
    if t == "collision":
        return [AlertDraft("SAF-03", "high", "safety", "Collision", f"Collision at {where}, {when}.", zid, e.id,
                           _rec("SAF-03"), family=fam, evidence=ev)]
    if t == "spill":
        return [AlertDraft("SAF-03", "warning", "safety", "Spill or leak", f"Spill or leak at {where}, {when}.",
                           zid, e.id, _rec("SAF-03"), family=fam, evidence=ev)]
    if t == "unattended_object":
        dwell = run.dwell
        sev = "warning" if p == "business" else "high"
        if zone and zone.restricted:
            sev = "high"
        sig = {"seen"}
        detail = ""
        if dwell >= config.UNATTENDED_MINUTES:
            sev = "high"
            sig.add("dwell")
            detail = f"still there after {dwell} min"
        return [AlertDraft("SEC-07", sev, "security", "Unattended object", f"{d.label} at {where}, {when}.",
                           zid, e.id, _rec("SEC-07"), family=fam, detail=detail,
                           signature=frozenset(sig), evidence=ev)]
    return []


# ---------------------------------------------------------------------------
def telemetry_rules(ctx):
    t = ctx.telemetry
    st = ctx.state
    if t is None:
        return []
    if t.status == "docked":
        for k in ("bat", "geo", "alt", "gps", "link", "wind"):
            st[k] = 0
        return []
    out = []
    when = fmt(ctx.minute)
    zid = t.zone
    ev = [ctx.frame_id] if ctx.frame_id else []
    fam = lambda k: f"drone:{k}:f{ctx.flight}"

    lvl = 2 if t.battery < config.BATTERY_CRIT else 1 if t.battery < config.BATTERY_WARN else 0
    if lvl > st.get("bat", 0):
        sev = "critical" if lvl == 2 else "warning"
        out.append(AlertDraft("DRN-01", sev, "drone", "Battery low",
                              f"Drone battery at {t.battery:.0f}% at {when}.", zid, None, _rec("DRN-01"),
                              family=fam("bat") + f":{lvl}", evidence=ev))
    st["bat"] = max(st.get("bat", 0), lvl)

    x0, x1, y0, y1 = config.GEOFENCE
    outside = not (x0 <= t.x <= x1 and y0 <= t.y <= y1)
    if outside and not st.get("geo"):
        out.append(AlertDraft("DRN-02", "critical", "drone", "Geofence breach",
                              f"Drone left the geofence at {when} (x={t.x:.0f} m, y={t.y:.0f} m).", zid, None,
                              _rec("DRN-02"), family=fam("geo") + f":{ctx.minute}", evidence=ev))
    st["geo"] = outside

    bad_alt = t.alt > config.ALT_MAX or (0.5 < t.alt < config.ALT_MIN and t.status == "airborne" and t.speed > 2)
    if bad_alt and not st.get("alt"):
        out.append(AlertDraft("DRN-03", "warning", "drone", "Altitude out of range",
                              f"Drone altitude {t.alt:.0f} m at {when} (allowed {config.ALT_MIN:.0f}-{config.ALT_MAX:.0f} m).",
                              zid, None, _rec("DRN-03"), family=fam("alt") + f":{ctx.minute}", evidence=ev))
    st["alt"] = bad_alt

    glvl = 2 if t.sats < config.SATS_CRIT else 1 if t.sats < config.SATS_WARN else 0
    if glvl > st.get("gps", 0):
        out.append(AlertDraft("DRN-04", "high" if glvl == 2 else "warning", "drone", "GPS degraded",
                              f"Only {t.sats} GPS satellites at {when}.", zid, None, _rec("DRN-04"),
                              family=fam("gps") + f":{glvl}", evidence=ev))
    st["gps"] = max(st.get("gps", 0), glvl) if glvl else 0

    llvl = 2 if t.link < config.LINK_CRIT else 1 if t.link < config.LINK_WARN else 0
    if llvl > st.get("link", 0):
        out.append(AlertDraft("DRN-05", "high" if llvl == 2 else "warning", "drone", "Weak control link",
                              f"Control link quality {t.link:.0f}% at {when}.", zid, None, _rec("DRN-05"),
                              family=fam("link") + f":{llvl}", evidence=ev))
    st["link"] = max(st.get("link", 0), llvl) if llvl else 0

    windy = t.wind > config.WIND_WARN
    if windy and not st.get("wind"):
        out.append(AlertDraft("DRN-06", "warning", "drone", "High wind",
                              f"Wind {t.wind:.1f} m/s at {when}.", zid, None, _rec("DRN-06"),
                              family=fam("wind") + f":{ctx.minute}", evidence=ev))
    st["wind"] = windy
    return out
