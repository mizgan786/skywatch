"""FastAPI app: serves the dashboard and a small JSON API.

Each browser gets its own session (sid) holding an independent index, entity memory and
replay position, so several reviewers can use the live demo at once without affecting
each other. Sessions live in memory and are evicted least-recently-used.
"""
from __future__ import annotations

import html
import os
import re
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import config, evaluate, llm, ontology as O, scenario
from .agent import Agent
from .config import RANK, fmt
from .pipeline import Session
from .rules import CATALOG

STATIC = Path(__file__).resolve().parent.parent / "static"
MAX_SESSIONS = 80
SID_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")

SESSION_TTL = 3 * 3600          # idle sessions are dropped after three hours
MAX_BODY = 64 * 1024            # most endpoints need far less than this
MAX_FRAME_BODY = 1_800_000      # one JPEG video frame, base64 in JSON
VIDEO_FRAMES_PER_SESSION = int(os.environ.get("SKYWATCH_MAX_VIDEO_FRAMES", "90"))
VIDEO_FRAMES_PER_DAY = int(os.environ.get("SKYWATCH_MAX_VIDEO_FRAMES_PER_DAY", "600"))   # protects the owner's API credit
RATE_PER_MIN = 900              # per client, all endpoints (dashboard playback is chatty)
RATE_HEAVY_PER_MIN = 90         # ingest / ask / scenario / reset

app = FastAPI(title="SkyWatch - Drone Security Analyst Agent", version="2.0")
app.add_middleware(GZipMiddleware, minimum_size=1024)

_DAYS = {}


def day_for(name):
    if name not in _DAYS:
        _DAYS[name] = scenario.build_day(name)
    return _DAYS[name]


DAY = day_for("standard")


class Bundle:
    def __init__(self):
        self.session = Session()
        self.agent = Agent(self.session)
        self.scenario = "standard"
        self.day = day_for("standard")
        self.epoch = uuid.uuid4().hex[:8]     # changes on reset / scenario change so clients can resync
        self.pos = 0
        self.video_frames = 0
        self.lock = threading.RLock()
        self.touched = time.time()
        self.chat = []


_SESSIONS: "OrderedDict[str, Bundle]" = OrderedDict()
_SLOCK = threading.Lock()


def bundle(sid: str) -> Bundle:
    if not SID_RE.match(sid or ""):
        raise HTTPException(400, "invalid session id")
    with _SLOCK:
        now = time.time()
        for k in [k for k, v in _SESSIONS.items() if now - v.touched > SESSION_TTL]:
            del _SESSIONS[k]
        b = _SESSIONS.get(sid)
        if b is None:
            b = _SESSIONS[sid] = Bundle()
            while len(_SESSIONS) > MAX_SESSIONS:
                _SESSIONS.popitem(last=False)
        _SESSIONS.move_to_end(sid)
        b.touched = time.time()
        return b


# ------------------------------------------------------------------------------ models
class StepReq(BaseModel):
    n: int = Field(1, ge=1, le=400)
    until: Optional[str] = None            # HH:MM, process ticks up to and including this time


class IngestReq(BaseModel):
    time: str = Field(..., max_length=12)
    text: Optional[str] = Field(None, max_length=600)
    location: Optional[str] = Field(None, max_length=60)
    telemetry: Optional[dict] = None


class VideoFrameReq(BaseModel):
    time: str = Field(..., max_length=12)
    image: str = Field(..., max_length=MAX_FRAME_BODY)
    location: Optional[str] = Field(None, max_length=60)


class AskReq(BaseModel):
    question: str = Field(..., min_length=1, max_length=400)


class AckReq(BaseModel):
    acked: bool = True


# --------------------------------------------------------------------------------- helpers
def zone_name(zid):
    z = config.ZONE_BY_ID.get(zid)
    return z.name if z else None


def _frame_view(f):
    return {"id": f["id"], "minute": f["minute"], "time": fmt(f["minute"]), "text": f["text"], "zone": f["zone"],
            "zone_name": zone_name(f["zone"]), "summary": f["summary"], "alt": f["alt"],
            "x": f["drone_x"], "y": f["drone_y"]}


def _alert_view(a):
    a = dict(a)
    a["time"] = fmt(a["minute"])
    a["zone_name"] = zone_name(a.get("zone"))
    return a


def _log_view(l):
    l = dict(l)
    l["time"] = fmt(l["minute"])
    l["zone_name"] = zone_name(l.get("zone"))
    return l


def state_of(b: Bundle):
    s = b.session
    st = s.store
    now = max(s.last_minute, 0)
    alerts = st.alerts(limit=10000)
    by_sev = {k: 0 for k in config.SEVERITIES}
    open_by_sev = {k: 0 for k in config.SEVERITIES}
    for a in alerts:
        by_sev[a["severity"]] += 1
        if not a["acked"]:
            open_by_sev[a["severity"]] += 1
    recent = [a for a in alerts if not a["acked"] and now - a["minute"] <= 30 and a["category"] != "drone"
              and RANK[a["severity"]] >= RANK["warning"]]
    top = max((RANK[a["severity"]] for a in recent), default=-1)
    threat = {-1: "clear", 0: "clear", 1: "watch", 2: "elevated", 3: "critical"}[top]
    ents = list(s.tracker.entities.values())
    present = [{"id": e.id, "label": e.label, "kind": e.kind, "role": e.role, "zone": e.zone,
                "zone_name": zone_name(e.zone), "last_seen": e.last_seen, "time": fmt(e.last_seen),
                "alert_rank": e.max_alert_rank, "x": round(e.x, 1), "y": round(e.y, 1)}
               for e in ents if s.last_minute >= 0 and now - e.last_seen <= config.ONSITE_RECENT_MINUTES]
    tel = s.last_tel.to_dict() if s.last_tel else None
    if tel:
        tel["zone_name"] = zone_name(tel["zone"])
    return {
        "minute": s.last_minute, "time": fmt(now) if s.last_minute >= 0 else "--:--",
        "period": config.period(now) if s.last_minute >= 0 else None,
        "pos": b.pos, "total": len(b.day), "done": b.pos >= len(b.day), "epoch": b.epoch,
        "scenario": b.scenario,
        "counts": st.counts(), "alerts": by_sev, "open_alerts": open_by_sev, "threat": threat,
        "entities": len(ents), "present": present, "drone": tel, "flights": s.flight,
        "llm": b.agent.llm.available, "site": config.SITE_NAME, "date": config.SIM_DATE,
    }


def _ingest_tick(b: Bundle, t):
    return b.session.ingest(t["minute"], text=t["text"], telemetry=t["telemetry"])


def _compact(res, b=None):
    tel = b.session.last_tel.to_dict() if b is not None and b.session.last_tel else None
    return {"minute": res["minute"], "time": res["time"], "frame_id": res["frame_id"], "tel": tel,
            "logs": [{**l, "time": res["time"]} for l in res["logs"]],
            "alerts": [{k: v for k, v in a.items() if k not in ("signature", "family")} | {"zone_name": zone_name(a["zone"])}
                       for a in res["alerts"]],
            "detections": res["detections"]}


# ------------------------------------------------------------------------------------ API
@app.get("/api/health")
def health():
    return {"ok": True, "sessions": len(_SESSIONS), "ticks": len(DAY), "version": app.version}


@app.get("/api/state")
def get_state(sid: str = "default"):
    b = bundle(sid)
    with b.lock:
        return state_of(b)


@app.post("/api/step")
def step(req: StepReq, sid: str = "default"):
    b = bundle(sid)
    with b.lock:
        out = []
        limit = None
        if req.until:
            try:
                limit = config.parse_hhmm(req.until)
            except ValueError as e:
                raise HTTPException(422, str(e))
        n = 0
        while b.pos < len(b.day) and (n < req.n or limit is not None):
            t = b.day[b.pos]
            if limit is not None and t["minute"] > limit:
                break
            out.append(_compact(_ingest_tick(b, t), b))
            b.pos += 1
            n += 1
            if limit is None and n >= req.n:
                break
        return {"ticks": out, "state": state_of(b)}


@app.post("/api/reset")
def reset(sid: str = "default"):
    b = bundle(sid)
    with b.lock:
        b.session.reset()
        b.agent = Agent(b.session)
        b.pos = 0
        b.epoch = uuid.uuid4().hex[:8]
        return state_of(b)


class ScenarioReq(BaseModel):
    name: str = Field(..., max_length=20)


@app.get("/api/scenarios")
def scenarios(sid: str = "default"):
    b = bundle(sid)
    return {"current": b.scenario, "scenarios": [{"id": k, **v} for k, v in scenario.SCENARIOS.items()]}


@app.post("/api/scenario")
def set_scenario(req: ScenarioReq, sid: str = "default"):
    if req.name not in scenario.SCENARIOS:
        raise HTTPException(422, "unknown scenario; choose one of " + ", ".join(scenario.SCENARIOS))
    b = bundle(sid)
    with b.lock:
        b.session.reset()
        b.agent = Agent(b.session)
        b.scenario = req.name
        b.day = day_for(req.name)
        b.pos = 0
        b.epoch = uuid.uuid4().hex[:8]
        return state_of(b)


@app.post("/api/ingest")
def ingest(req: IngestReq, sid: str = "default"):
    b = bundle(sid)
    try:
        minute = config.parse_hhmm(req.time)
    except ValueError as e:
        raise HTTPException(422, str(e))
    text = (req.text or "").strip() or None
    if text is None and not req.telemetry and not req.location:
        raise HTTPException(422, "provide a frame description, a location or telemetry values")
    with b.lock:
        tel = None
        if req.telemetry or req.location:
            base = (b.session.last_tel.to_dict() if b.session.last_tel else
                    dict(x=0, y=0, alt=30.0, speed=0, heading=0, battery=100.0, sats=14, link=95.0, wind=3.0))
            base.pop("id", None)
            base["status"] = "hovering" if base.get("status", "docked") == "docked" else base["status"]
            if base.get("alt", 0) < 2:
                base["alt"] = 30.0
            if req.location and not req.telemetry:
                zid = O.zone_from_location(req.location)
                z = config.ZONE_BY_ID.get(zid) if zid else None
                if z:
                    base.update(x=z.x, y=z.y, zone=zid)
            allowed = {"x", "y", "alt", "speed", "heading", "battery", "sats", "link", "wind", "status", "zone"}
            for k, v in (req.telemetry or {}).items():
                if k not in allowed:
                    raise HTTPException(422, f"unknown telemetry field {k!r}")
                if k in ("status", "zone"):
                    base[k] = str(v)[:20]
                else:
                    try:
                        base[k] = float(v)
                    except (TypeError, ValueError):
                        raise HTTPException(422, f"telemetry field {k!r} must be a number")
            base["sats"] = int(base.get("sats", 14))
            if "zone" not in (req.telemetry or {}) and ("x" in (req.telemetry or {}) or "y" in (req.telemetry or {})):
                base["zone"] = None
            tel = base
        res = b.session.ingest(minute, text=text, telemetry=tel, location=req.location if not tel else None)
        out = _compact(res, b)
        out["late"] = minute < b.session.last_minute
        return {"tick": out, "state": state_of(b)}


VISION = llm.Vision()
_DAILY = {"day": "", "n": 0}
_DLOCK = threading.Lock()


def _daily_take():
    today = time.strftime("%Y-%m-%d", time.gmtime())
    with _DLOCK:
        if _DAILY["day"] != today:
            _DAILY.update(day=today, n=0)
        if _DAILY["n"] >= VIDEO_FRAMES_PER_DAY:
            return False
        _DAILY["n"] += 1
        return True


@app.get("/api/video/status")
def video_status(sid: str = "default"):
    b = bundle(sid)
    return {"available": VISION.available, "provider": VISION.provider, "model": VISION.model if VISION.available else None,
            "max_frames": VIDEO_FRAMES_PER_SESSION, "used": b.video_frames, "active": b.scenario == "video"}


@app.post("/api/video/start")
def video_start(sid: str = "default"):
    """Begin a video analysis: an empty index, no simulated day. Frames then arrive through /api/video/frame."""
    b = bundle(sid)
    with b.lock:
        b.session.reset()
        b.agent = Agent(b.session)
        b.scenario = "video"
        b.day = []
        b.pos = 0
        b.video_frames = 0
        b.epoch = uuid.uuid4().hex[:8]
        return state_of(b)


@app.post("/api/video/frame")
def video_frame(req: VideoFrameReq, sid: str = "default"):
    """Describe one frame with the vision model, then run that description through the normal pipeline."""
    b = bundle(sid)
    if not VISION.available:
        raise HTTPException(503, "Video analysis is not set up on this server. Add OPENAI_API_KEY as an environment variable.")
    if b.scenario != "video":
        raise HTTPException(409, "Start a video analysis first.")
    try:
        config.parse_hhmm(req.time)
        llm.parse_data_url(req.image)           # validate before spending anything
    except ValueError as e:
        raise HTTPException(422, str(e))
    except llm.VisionError as e:
        raise HTTPException(e.status, str(e))
    if b.video_frames >= VIDEO_FRAMES_PER_SESSION:
        raise HTTPException(429, f"Frame limit reached for this session ({VIDEO_FRAMES_PER_SESSION}). Reset to start again.")
    if not _daily_take():
        raise HTTPException(429, "The daily video analysis limit for this demo has been reached. Try again tomorrow.")
    try:
        caption = VISION.caption(req.image)
    except llm.VisionError as e:
        raise HTTPException(e.status, str(e))
    b.video_frames += 1
    res = ingest(IngestReq(time=req.time, text=caption, location=req.location), sid)
    res["caption"] = caption
    return res


@app.get("/api/frames")
def frames(sid: str = "default", start: Optional[str] = None, end: Optional[str] = None, q: Optional[str] = None,
           obj: Optional[str] = Query(None, max_length=120), entity_id: Optional[str] = Query(None, max_length=12),
           limit: int = Query(60, ge=1, le=500), offset: int = Query(0, ge=0), has_detections: bool = False):
    b = bundle(sid)
    try:
        s_, e_ = (config.parse_hhmm(start) if start else None), (config.parse_hhmm(end) if end else None)
    except ValueError as e:
        raise HTTPException(422, str(e))
    with b.lock:
        rows = b.session.store.frames(s_, e_, limit=5000, text=q)
        ids = None
        if obj:
            flt = O.parse_object_phrase(obj)
            if flt.empty():
                raise HTTPException(422, "no known object in that query; try 'truck', 'person', 'blue ford' or 'fire'")
            ids = {d["frame_id"] for d in b.session.store.query_detections(flt, s_, e_, limit=5000)}
        if entity_id:
            by_ent = {r["frame_id"] for r in b.session.store._rows(
                "SELECT DISTINCT frame_id FROM detections WHERE entity_id=?", (entity_id,))}
            ids = by_ent if ids is None else ids & by_ent
        if ids is not None:
            rows = [r for r in rows if r["id"] in ids]
        if has_detections:
            rows = [r for r in rows if r["summary"] != "nothing notable"]
        total = len(rows)
        return {"total": total, "frames": [_frame_view(r) for r in rows[offset:offset + limit]]}


@app.get("/api/frame/{frame_id}")
def frame(frame_id: int, sid: str = "default"):
    b = bundle(sid)
    with b.lock:
        f = b.session.store.frame(frame_id)
        if not f:
            raise HTTPException(404, "frame not found")
        v = _frame_view(f)
        v["detections"] = f["detections"]
        v["alerts"] = [_alert_view(a) for a in f["alerts"]]
        v["logs"] = [_log_view(l) for l in f["logs"]]
        prev = b.session.store._rows("SELECT id FROM frames WHERE id<? ORDER BY id DESC LIMIT 1", (frame_id,))
        nxt = b.session.store._rows("SELECT id FROM frames WHERE id>? ORDER BY id LIMIT 1", (frame_id,))
        v["prev"], v["next"] = (prev[0]["id"] if prev else None), (nxt[0]["id"] if nxt else None)
        return v


@app.get("/api/logs")
def logs(sid: str = "default", start: Optional[str] = None, end: Optional[str] = None,
         entity_id: Optional[str] = None, limit: int = Query(300, ge=1, le=2000)):
    b = bundle(sid)
    try:
        s_, e_ = (config.parse_hhmm(start) if start else None), (config.parse_hhmm(end) if end else None)
    except ValueError as e:
        raise HTTPException(422, str(e))
    with b.lock:
        rows = b.session.store.logs(s_, e_, entity_id=entity_id, limit=limit)
        return {"logs": [_log_view(r) for r in rows]}


@app.get("/api/alerts")
def alerts(sid: str = "default", severity: Optional[str] = None, category: Optional[str] = None,
           start: Optional[str] = None, end: Optional[str] = None, entity_id: Optional[str] = None,
           limit: int = Query(300, ge=1, le=2000)):
    b = bundle(sid)
    if severity and severity not in config.SEVERITIES:
        raise HTTPException(422, "severity must be one of " + ", ".join(config.SEVERITIES))
    try:
        s_, e_ = (config.parse_hhmm(start) if start else None), (config.parse_hhmm(end) if end else None)
    except ValueError as e:
        raise HTTPException(422, str(e))
    with b.lock:
        rows = b.session.store.alerts(severity, category, s_, e_, entity_id, limit)
        return {"alerts": [_alert_view(r) for r in rows]}


@app.post("/api/alerts/{alert_id}/ack")
def ack(alert_id: int, req: AckReq, sid: str = "default"):
    b = bundle(sid)
    with b.lock:
        if not b.session.store.ack_alert(alert_id, req.acked):
            raise HTTPException(404, "alert not found")
        return {"ok": True}


@app.get("/api/telemetry")
def telemetry(sid: str = "default", max_points: int = Query(360, ge=10, le=2000)):
    b = bundle(sid)
    with b.lock:
        rows = b.session.store.telemetry()
        if len(rows) > max_points:
            step_ = len(rows) / max_points
            rows = [rows[int(i * step_)] for i in range(max_points)] + [rows[-1]]
        return {"telemetry": rows}


@app.get("/api/entities")
def entities(sid: str = "default"):
    b = bundle(sid)
    with b.lock:
        out = []
        for e in b.session.tracker.entities.values():
            d = e.to_dict()
            d["zone_name"] = zone_name(e.zone)
            d["zones_named"] = [zone_name(z) for z in e.zones if z]
            d["first_time"], d["last_time"] = fmt(e.first_seen), fmt(e.last_seen)
            d["alert_rank"] = e.max_alert_rank
            out.append(d)
        return {"entities": sorted(out, key=lambda x: x["first_seen"])}


@app.get("/api/timeline")
def timeline(sid: str = "default", bucket: int = Query(30, ge=5, le=120)):
    b = bundle(sid)
    with b.lock:
        n = (24 * 60) // bucket
        rows = [{"start": i * bucket, "label": fmt(i * bucket), "frames": 0, "events": 0,
                 "alerts": {k: 0 for k in config.SEVERITIES}, "top": None} for i in range(n)]
        for f in b.session.store.frames(limit=5000):
            i = min(n - 1, f["minute"] // bucket)
            if f["summary"] != "nothing notable":
                rows[i]["frames"] += 1
        for l in b.session.store.logs(limit=5000):
            rows[min(n - 1, l["minute"] // bucket)]["events"] += 1
        for a in b.session.store.alerts(limit=5000):
            r = rows[min(n - 1, a["minute"] // bucket)]
            r["alerts"][a["severity"]] += 1
            if r["top"] is None or RANK[a["severity"]] > RANK[r["top"]]:
                r["top"] = a["severity"]
        return {"bucket": bucket, "buckets": rows, "now": b.session.last_minute}


@app.get("/api/summary")
def summary(sid: str = "default"):
    b = bundle(sid)
    with b.lock:
        r = b.agent.summary()
        return {"summary": r["text"], "engine": r["engine"], "time": fmt(max(b.session.last_minute, 0))}


@app.post("/api/ask")
def ask(req: AskReq, sid: str = "default"):
    b = bundle(sid)
    with b.lock:
        r = b.agent.ask(req.question)
        for x in r["results"]:
            if x.get("zone"):
                x["zone_name"] = zone_name(x["zone"])
        return r


@app.get("/api/rules")
def rules():
    return {"rules": CATALOG, "thresholds": {
        "loiter_minutes": config.LOITER_MINUTES, "unattended_minutes": config.UNATTENDED_MINUTES,
        "battery_warn": config.BATTERY_WARN, "battery_crit": config.BATTERY_CRIT,
        "business_hours": [fmt(config.BUSINESS[0]), fmt(config.BUSINESS[1])]}}


@app.get("/api/zones")
def zones():
    return {"site": config.SITE_NAME, "geofence": config.GEOFENCE, "home": config.HOME,
            "zones": [{"id": z.id, "name": z.name, "x": z.x, "y": z.y, "w": z.w, "h": z.h,
                       "restricted": z.restricted, "boundary": z.boundary} for z in config.ZONES]}


@app.get("/api/export")
def export(sid: str = "default"):
    b = bundle(sid)
    with b.lock:
        st = b.session.store
        data = {"site": config.SITE_NAME, "date": config.SIM_DATE, "summary": b.agent.summary()["text"],
                "frames": [_frame_view(f) for f in st.frames(limit=5000)],
                "logs": [_log_view(l) for l in st.logs(limit=5000)],
                "alerts": [_alert_view(a) for a in st.alerts(limit=5000)],
                "entities": [e.to_dict() for e in b.session.tracker.entities.values()]}
        return JSONResponse(data, headers={"Content-Disposition": 'attachment; filename="skywatch-export.json"'})


@app.get("/api/eval")
def eval_endpoint():
    return evaluate.run()


_SEV_LABEL = {"critical": "Critical", "high": "High", "warning": "Warning", "info": "Info"}


@app.get("/api/report", response_class=HTMLResponse)
def report(sid: str = "default"):
    """A printable, self-contained day report. All dynamic text is escaped."""
    b = bundle(sid)
    e = html.escape
    with b.lock:
        st = b.session.store
        summ = b.agent.summary()["text"]
        al = sorted(st.alerts(limit=5000), key=lambda a: (-RANK[a["severity"]], a["minute"]))
        logs_ = st.logs(limit=5000)
        ents = sorted(b.session.tracker.entities.values(), key=lambda x: x.first_seen)
        counts = st.counts()
        upto = fmt(max(b.session.last_minute, 0))
        rows_a = "".join(
            f"<tr class='{e(a['severity'])}'><td>{fmt(a['minute'])}</td><td>{e(_SEV_LABEL.get(a['severity'], a['severity']))}</td>"
            f"<td>{e(a['rule_id'])}</td><td>{e(a['title'])}</td><td>{e(a['message'])}</td>"
            f"<td>{e(a['recommendation'] or '')}</td></tr>" for a in al) or "<tr><td colspan=6>No alerts so far.</td></tr>"
        rows_e = "".join(
            f"<tr><td>{e(x.id)}</td><td>{e(x.label)}</td><td>{e(x.kind)}</td><td>{fmt(x.first_seen)}</td><td>{fmt(x.last_seen)}</td>"
            f"<td>{x.sightings} sightings</td></tr>" for x in ents)
        rows_l = "".join(f"<tr><td>{fmt(l['minute'])}</td><td>{e(l['text'])}</td></tr>" for l in logs_)
        body = f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>SkyWatch day report</title>
<meta name="viewport" content="width=device-width,initial-scale=1"><style>
body{{font:15px/1.5 system-ui,sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem;color:#16212b}}
h1{{margin:0}} h2{{margin-top:2rem;border-bottom:1px solid #b9c4cf;padding-bottom:.2rem}}
table{{border-collapse:collapse;width:100%;font-size:13px}} td,th{{border-bottom:1px solid #dde4ea;padding:4px 6px;text-align:left;vertical-align:top}}
tr.critical td:nth-child(2){{color:#a1182b;font-weight:700}} tr.high td:nth-child(2){{color:#b4410a;font-weight:700}}
tr.warning td:nth-child(2){{color:#8a6500;font-weight:700}} .sum{{font-size:18px}} @media print{{body{{margin:0}}}}
</style></head><body>
<h1>{e(config.SITE_NAME)}: day report</h1><p>{e(config.SIM_DATE)}, data up to {upto}. Scenario: {e(b.scenario)}.</p>
<p class="sum">{e(summ)}</p>
<p>{counts.get('frames', 0)} frames indexed, {len(logs_)} log entries, {len(al)} alerts, {len(ents)} tracked objects.</p>
<h2>Alerts</h2><table><tr><th>Time</th><th>Severity</th><th>Rule</th><th>Title</th><th>What happened</th><th>Suggested action</th></tr>{rows_a}</table>
<h2>Tracked objects</h2><table><tr><th>ID</th><th>Object</th><th>Type</th><th>First seen</th><th>Last seen</th><th></th></tr>{rows_e}</table>
<h2>Activity log</h2><table>{rows_l}</table>
</body></html>"""
        return HTMLResponse(body, headers={"Cache-Control": "no-store"})


# ------------------------------------------------------------------------------- middleware
_BUCKETS = {}
_BLOCK = threading.Lock()


def _allow(key, per_min):
    now = time.monotonic()
    with _BLOCK:
        if len(_BUCKETS) > 5000:
            for k in [k for k, (_, t) in _BUCKETS.items() if now - t > 120]:
                del _BUCKETS[k]
        tokens, last = _BUCKETS.get(key, (float(per_min), now))
        tokens = min(float(per_min), tokens + (now - last) * per_min / 60.0)
        if tokens < 1:
            _BUCKETS[key] = (tokens, now)
            return False
        _BUCKETS[key] = (tokens - 1, now)
        return True


_HEAVY = ("/api/ingest", "/api/ask", "/api/scenario", "/api/reset", "/api/video")
_HEADERS = {"X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "X-Frame-Options": "SAMEORIGIN",
            "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                                       "font-src https://fonts.gstatic.com; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'self' https://*.hf.space"}


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    if path.startswith("/api/"):
        ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip()
              or (request.client.host if request.client else "?"))
        if not _allow(("all", ip), RATE_PER_MIN) or (path.startswith(_HEAVY) and request.method == "POST"
                                                       and not _allow(("heavy", ip), RATE_HEAVY_PER_MIN)):
            return JSONResponse({"detail": "Too many requests. Slow down a little and retry."}, status_code=429,
                                headers={"Retry-After": "5"})
        try:
            limit = MAX_FRAME_BODY + 4096 if path == "/api/video/frame" else MAX_BODY
            if int(request.headers.get("content-length", "0") or 0) > limit:
                return JSONResponse({"detail": "Request body too large."}, status_code=413)
        except ValueError:
            return JSONResponse({"detail": "Bad content-length."}, status_code=400)
    try:
        resp = await call_next(request)
    except Exception:                      # never leak a stack trace to the browser
        resp = JSONResponse({"detail": "Internal error. The session is still usable; try again."}, status_code=500)
    for k, v in _HEADERS.items():
        resp.headers.setdefault(k, v)
    return resp


# ----------------------------------------------------------------------------------- static
if STATIC.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


@app.get("/")
def index():
    f = STATIC / "index.html"
    if not f.exists():
        return JSONResponse({"message": "SkyWatch API is running; dashboard not built yet. See /docs."})
    return FileResponse(str(f), headers={"Cache-Control": "no-cache"})
