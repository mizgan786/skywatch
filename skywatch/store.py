"""SQLite frame index: every frame, detection, log line, alert and telemetry
sample is stored with its timestamp, so the agent can answer by time or by
object ("show all truck events") without re-reading the video.

FTS5 gives free-text search over frame descriptions; structured columns give
exact filters. One in-memory database per session.
"""
from __future__ import annotations

import json
import sqlite3
import threading

from . import config
from .config import fmt

SCHEMA = """
CREATE TABLE telemetry(id INTEGER PRIMARY KEY, minute INT, x REAL, y REAL, alt REAL, speed REAL,
  heading REAL, battery REAL, sats INT, link REAL, wind REAL, status TEXT, zone TEXT);
CREATE TABLE frames(id INTEGER PRIMARY KEY, minute INT, ts TEXT, text TEXT, zone TEXT,
  drone_x REAL, drone_y REAL, alt REAL, summary TEXT);
CREATE VIRTUAL TABLE frames_fts USING fts5(text, content='', tokenize='porter unicode61');
CREATE TABLE detections(id INTEGER PRIMARY KEY, frame_id INT, minute INT, entity_id TEXT, kind TEXT,
  type TEXT, label TEXT, zone TEXT, color TEXT, make TEXT, model TEXT, plate TEXT, role TEXT,
  activity TEXT, activities TEXT, attrs TEXT, count INT);
CREATE INDEX det_entity ON detections(entity_id);
CREATE INDEX det_minute ON detections(minute);
CREATE INDEX det_type ON detections(kind, type);
CREATE TABLE logs(id INTEGER PRIMARY KEY, minute INT, ts TEXT, frame_id INT, entity_id TEXT, kind TEXT,
  type TEXT, event TEXT, zone TEXT, text TEXT);
CREATE TABLE alerts(id INTEGER PRIMARY KEY, minute INT, ts TEXT, frame_id INT, rule_id TEXT, severity TEXT,
  category TEXT, title TEXT, message TEXT, detail TEXT, zone TEXT, entity_id TEXT, recommendation TEXT,
  evidence TEXT, acked INT DEFAULT 0);
CREATE INDEX alert_minute ON alerts(minute);
"""


class Store:
    def __init__(self):
        self.db = sqlite3.connect(":memory:", check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        self.db.executescript(SCHEMA)

    # ---------------------------------------------------------------- writes
    def add_telemetry(self, t) -> int:
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO telemetry(minute,x,y,alt,speed,heading,battery,sats,link,wind,status,zone) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (t.minute, t.x, t.y, t.alt, t.speed, t.heading, t.battery, t.sats, t.link, t.wind, t.status, t.zone))
            t.id = cur.lastrowid
            return t.id

    def add_frame(self, minute, text, zone, tel, detections) -> int:
        summary = "; ".join(d.label + (f" at {config.ZONE_BY_ID[d.zone].name}" if d.zone in config.ZONE_BY_ID else "")
                            for d in detections) or "nothing notable"
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO frames(minute,ts,text,zone,drone_x,drone_y,alt,summary) VALUES(?,?,?,?,?,?,?,?)",
                (minute, config.iso(minute), text, zone, getattr(tel, "x", None), getattr(tel, "y", None),
                 getattr(tel, "alt", None), summary))
            fid = cur.lastrowid
            fts_text = text + " " + " ".join(d.label for d in detections)
            self.db.execute("INSERT INTO frames_fts(rowid,text) VALUES(?,?)", (fid, fts_text))
            for d in detections:
                self.db.execute(
                    "INSERT INTO detections(frame_id,minute,entity_id,kind,type,label,zone,color,make,model,plate,role,activity,activities,attrs,count) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (fid, minute, d.entity_id, d.kind, d.type, d.label, d.zone, d.color, d.make, d.model, d.plate,
                     d.role, d.activity, json.dumps(d.activities), json.dumps(d.attrs), d.count))
            return fid

    def add_log(self, minute, frame_id, entity, event, zone, text):
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO logs(minute,ts,frame_id,entity_id,kind,type,event,zone,text) VALUES(?,?,?,?,?,?,?,?,?)",
                (minute, config.iso(minute), frame_id, entity.id if entity else None,
                 entity.kind if entity else None, entity.type if entity else None, event, zone, text))
            return cur.lastrowid

    def add_alert(self, minute, frame_id, a) -> int:
        with self.lock:
            cur = self.db.execute(
                "INSERT INTO alerts(minute,ts,frame_id,rule_id,severity,category,title,message,detail,zone,entity_id,recommendation,evidence) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (minute, config.iso(minute), frame_id, a.rule_id, a.severity, a.category, a.title, a.message,
                 a.detail, a.zone, a.entity_id, a.recommendation, json.dumps(a.evidence)))
            return cur.lastrowid

    def ack_alert(self, alert_id: int, acked=True) -> bool:
        with self.lock:
            cur = self.db.execute("UPDATE alerts SET acked=? WHERE id=?", (1 if acked else 0, alert_id))
            return cur.rowcount > 0

    # ---------------------------------------------------------------- reads
    def _rows(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def counts(self):
        with self.lock:
            return {t: self.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                    for t in ("telemetry", "frames", "detections", "logs", "alerts")}

    def frames(self, start=None, end=None, limit=500, offset=0, text=None):
        sql, args = "SELECT * FROM frames", []
        where = []
        if start is not None:
            where.append("minute>=?"); args.append(start)
        if end is not None:
            where.append("minute<=?"); args.append(end)
        if text:
            ids = self.fts(text, limit=2000)
            if not ids:
                return []
            where.append(f"id IN ({','.join('?' * len(ids))})"); args += ids
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY minute, id LIMIT ? OFFSET ?"
        return self._rows(sql, args + [limit, offset])

    def frame(self, fid):
        rows = self._rows("SELECT * FROM frames WHERE id=?", (fid,))
        if not rows:
            return None
        f = rows[0]
        f["detections"] = self.detections_for_frame(fid)
        f["alerts"] = self._rows("SELECT * FROM alerts WHERE frame_id=? ORDER BY id", (fid,))
        f["logs"] = self._rows("SELECT * FROM logs WHERE frame_id=? ORDER BY id", (fid,))
        return f

    def detections_for_frame(self, fid):
        rows = self._rows("SELECT * FROM detections WHERE frame_id=? ORDER BY id", (fid,))
        for r in rows:
            r["activities"] = json.loads(r["activities"] or "[]")
            r["attrs"] = json.loads(r["attrs"] or "[]")
        return rows

    def fts(self, query, limit=200):
        toks = [t for t in __import__("re").findall(r"[A-Za-z0-9]+", query) if len(t) > 1]
        if not toks:
            return []
        q = " ".join(f'"{t}"' for t in toks)
        with self.lock:
            try:
                rows = self.db.execute(
                    "SELECT rowid FROM frames_fts WHERE frames_fts MATCH ? ORDER BY rowid LIMIT ?", (q, limit)).fetchall()
            except sqlite3.OperationalError:
                return []
        return [r[0] for r in rows]

    def logs(self, start=None, end=None, entity_id=None, kind=None, limit=1000):
        sql, args, where = "SELECT * FROM logs", [], []
        if start is not None:
            where.append("minute>=?"); args.append(start)
        if end is not None:
            where.append("minute<=?"); args.append(end)
        if entity_id:
            where.append("entity_id=?"); args.append(entity_id)
        if kind:
            where.append("kind=?"); args.append(kind)
        if where:
            sql += " WHERE " + " AND ".join(where)
        return self._rows(sql + " ORDER BY minute, id LIMIT ?", args + [limit])

    def alerts(self, severity=None, category=None, start=None, end=None, entity_id=None, limit=500):
        sql, args, where = "SELECT * FROM alerts", [], []
        if severity:
            where.append("severity=?"); args.append(severity)
        if category:
            where.append("category=?"); args.append(category)
        if start is not None:
            where.append("minute>=?"); args.append(start)
        if end is not None:
            where.append("minute<=?"); args.append(end)
        if entity_id:
            where.append("entity_id=?"); args.append(entity_id)
        if where:
            sql += " WHERE " + " AND ".join(where)
        rows = self._rows(sql + " ORDER BY minute, id LIMIT ?", args + [limit])
        for r in rows:
            r["evidence"] = json.loads(r["evidence"] or "[]")
        return rows

    def telemetry(self, start=None, end=None, limit=3000):
        sql, args, where = "SELECT * FROM telemetry", [], []
        if start is not None:
            where.append("minute>=?"); args.append(start)
        if end is not None:
            where.append("minute<=?"); args.append(end)
        if where:
            sql += " WHERE " + " AND ".join(where)
        return self._rows(sql + " ORDER BY minute, id LIMIT ?", args + [limit])

    def query_detections(self, flt, start=None, end=None, zone=None, limit=2000):
        """Structured object query: detections joined with frames, newest last."""
        where, args = [], []
        if flt is not None and not flt.empty():
            ors = []
            if flt.kinds:
                ors.append(f"kind IN ({','.join('?' * len(flt.kinds))})"); args += list(flt.kinds)
            if flt.types:
                ors.append(f"type IN ({','.join('?' * len(flt.types))})"); args += list(flt.types)
            if flt.roles:
                ors.append(f"role IN ({','.join('?' * len(flt.roles))})"); args += list(flt.roles)
            if flt.substrings:
                for s in flt.substrings:
                    ors.append("(LOWER(COALESCE(model,'')) LIKE ? OR LOWER(COALESCE(make,'')) LIKE ? OR LOWER(COALESCE(plate,'')) LIKE ? OR LOWER(label) LIKE ?)")
                    args += [f"%{s}%"] * 4
            # type/kind/role terms OR together (people OR trucks); colours AND with them
            if ors:
                where.append("(" + " OR ".join(ors) + ")")
            if flt.colors:
                where.append(f"LOWER(COALESCE(color,'')) IN ({','.join('?' * len(flt.colors))})"); args += list(flt.colors)
        if start is not None:
            where.append("minute>=?"); args.append(start)
        if end is not None:
            where.append("minute<=?"); args.append(end)
        if zone:
            where.append("zone=?"); args.append(zone)
        sql = "SELECT * FROM detections"
        if where:
            sql += " WHERE " + " AND ".join(where)
        rows = self._rows(sql + " ORDER BY minute, id LIMIT ?", args + [limit])
        for r in rows:
            r["activities"] = json.loads(r["activities"] or "[]")
            r["attrs"] = json.loads(r["attrs"] or "[]")
        return rows
