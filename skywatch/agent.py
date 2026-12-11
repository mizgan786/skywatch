"""The analyst agent: answers questions over everything the drone has seen so far.

Pipeline for a question:
  1. parse   - time windows ("at midnight", "between 12 and 13"), zones, object filter
  2. route   - summary | inventory | alerts | status | count | drone | events | activity | search
  3. retrieve- structured queries against the SQLite index and the entity memory
  4. compose - short answer + the rows it was built from (clickable in the UI)
Follow-ups ("and after midnight?", "when did it leave?") reuse the previous filter.
"""
from __future__ import annotations

import re

from . import config, ontology as O
from .config import RANK, fmt
from .llm import LLM

DAY_END = 24 * 60 - 1

_NAMED = {"midnight": "00:00", "noon": "12:00", "midday": "12:00"}
_TIME_RE = re.compile(
    r"\b(?:(?P<h1>\d{1,2}):(?P<m1>\d{2})\s*(?P<a1>am|pm)?"
    r"|(?P<h2>\d{1,2})\s*(?P<a2>am|pm)"
    r"|(?:(?<=at )|(?<=after )|(?<=before )|(?<=between )|(?<=from )|(?<=and )|(?<=to )|(?<=until )|(?<=around )|(?<=since )|(?<=till )|(?<=by )|(?<=past ))"
    r"(?P<h3>\d{1,2})\b(?!\s*(?:times|events|frames|alerts|people|persons|vehicles|trucks|cars|minutes|mins|min|hours|hrs|x)))",
    re.I)
_PERIODS = [
    (r"\bearly morning\b", [(4 * 60, 9 * 60)], "early morning"),
    (r"\bmorning\b", [(5 * 60, 12 * 60)], "morning"),
    (r"\bafternoon\b", [(12 * 60, 17 * 60)], "afternoon"),
    (r"\bevening\b", [(17 * 60, 21 * 60)], "evening"),
    (r"\bafter[- ]hours\b", [(19 * 60, DAY_END), (0, 7 * 60)], "after hours"),
    (r"\b(?:business|working|office) hours\b|\bdaytime\b", [(7 * 60, 19 * 60)], "business hours"),
    (r"\b(?:overnight|at night|night[- ]?time|during the night|last night|tonight)\b", [(22 * 60, DAY_END), (0, 5 * 60)], "night"),
]
_SEV_WORDS = {"critical": "critical", "high": "high", "warning": "warning", "warnings": "warning", "info": "info"}
_FOLLOWUP = re.compile(r"^\s*(?:and|what about|how about|also|then)\b|\b(?:it|they|them|those|that one|he|she|him|her|same)\b", re.I)


def _hm(h, m, ap):
    h, m = int(h), int(m or 0)
    ap = (ap or "").lower()
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    return min(h, 23) * 60 + min(m, 59)


def _merge(ws):
    ws = sorted(ws)
    out = []
    for s, e in ws:
        if out and s <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def parse_windows(q: str, clock: int = DAY_END):
    """-> (windows, label). windows is [] for 'whole day'."""
    low = q.lower()
    for w, v in _NAMED.items():
        low = re.sub(rf"\b{w}\b", v, low)
    toks = list(_TIME_RE.finditer(low))
    windows, label, used = [], "", set()
    for i, m in enumerate(toks):
        if i in used:
            continue
        if m.group("h1"):
            t = _hm(m.group("h1"), m.group("m1"), m.group("a1"))
        elif m.group("h2"):
            t = _hm(m.group("h2"), 0, m.group("a2"))
        else:
            t = _hm(m.group("h3"), 0, None)
        before = low[max(0, m.start() - 10):m.start()]
        nxt = toks[i + 1] if i + 1 < len(toks) else None
        if re.search(r"(?:between|from)\s*$", before) and nxt is not None and re.fullmatch(
                r"\s*(?:and|to|until|till|-|–)\s*", low[m.end():nxt.start()]):
            if nxt.group("h1"):
                t2 = _hm(nxt.group("h1"), nxt.group("m1"), nxt.group("a1"))
            elif nxt.group("h2"):
                t2 = _hm(nxt.group("h2"), 0, nxt.group("a2"))
            else:
                t2 = _hm(nxt.group("h3"), 0, None)
            used.add(i + 1)
            if t2 >= t:
                windows.append((t, t2))
            else:
                windows += [(t, DAY_END), (0, t2)]
            label += f"between {fmt(t)} and {fmt(t2)} "
        elif re.search(r"(?:after|since)\s*$", before):
            windows.append((t, DAY_END)); label += f"after {fmt(t)} "
        elif re.search(r"(?:before|until|till|by)\s*$", before):
            windows.append((0, t)); label += f"before {fmt(t)} "
        else:
            lo, hi = t - 10, t + 10
            if lo < 0:
                windows += [(0, hi), (DAY_END + lo + 1, DAY_END)]
            elif hi > DAY_END:
                windows += [(lo, DAY_END), (0, hi - DAY_END - 1)]
            else:
                windows.append((lo, hi))
            label += f"around {fmt(t)} "
    if not windows:
        mrel = re.search(r"\b(?:last|past)\s+(\d+|an?|one)?\s*(hour|minute|min)s?\b", low)
        if mrel:
            n = mrel.group(1)
            n = 1 if n in (None, "a", "an", "one") else int(n)
            span = n * (60 if mrel.group(2) == "hour" else 1)
            windows.append((max(0, clock - span), clock))
            label = f"in the last {n} {'hour' if mrel.group(2) == 'hour' else 'minute'}{'s' if n != 1 else ''} "
        else:
            for pat, wins, name in _PERIODS:
                if re.search(pat, low):
                    windows += wins
                    label = f"in the {name} " if name not in ("after hours", "business hours", "night") else f"during {name} "
                    break
    return _merge(windows), label.strip()


def _prio(rule_id):
    from .rules import _PRIORITY
    return _PRIORITY.index(rule_id) if rule_id in _PRIORITY else 99


def _sql_windows(windows, col="minute"):
    if not windows:
        return "", []
    sql = "(" + " OR ".join(f"({col} BETWEEN ? AND ?)" for _ in windows) + ")"
    args = [x for w in windows for x in w]
    return sql, args


def _in_windows(minute, windows):
    return not windows or any(s <= minute <= e for s, e in windows)


class Agent:
    def __init__(self, session, llm=None):
        self.s = session
        self.llm = llm or LLM()
        self.prev = {"flt": None, "intent": None, "zones": []}

    # ---------------------------------------------------------------- helpers
    @property
    def clock(self):
        return max(self.s.last_minute, 0)

    def _entities(self):
        return list(self.s.tracker.entities.values())

    def match_entities(self, flt):
        out = []
        for e in self._entities():
            blob = " ".join([e.label, e.make or "", e.model or "", e.plate or "", " ".join(e.garments),
                             " ".join(sorted(e.attrs)), e.type, e.role]).lower()
            ors = []
            if flt.kinds:
                ors.append(e.kind in flt.kinds)
            if flt.types:
                ors.append(e.type in flt.types or (e.type == "emergency" and "fire" in flt.types and False))
            if flt.roles:
                ors.append(e.role in flt.roles)
            for sub in flt.substrings:
                ors.append(sub in blob.replace("-", ""))
            if ors and not any(ors):
                continue
            if flt.colors and not all((e.color == c) or (c in e.label.lower()) for c in flt.colors):
                continue
            out.append(e)
        return out

    def _topic(self, q, flt):
        words = [w for w in re.findall(r"[a-z0-9\-]+", q.lower())
                 if w not in O._STOP and w not in _SEV_WORDS and not w.isdigit() and w not in
                 {"events", "event", "many", "much", "show", "list", "give", "all", "when", "where", "who",
                  "what", "did", "was", "were", "is", "are", "there", "any", "alerts", "alert", "times", "how"}]
        return " ".join(words) or "everything"

    def _zone_label(self, zones):
        return " / ".join(config.ZONE_BY_ID[z].name.lower() for z in zones)

    # ------------------------------------------------------------------ main
    def ask(self, question: str) -> dict:
        q = (question or "").strip()
        if not q:
            return self._reply("Ask me about vehicles, people, alerts or a time window, for example "
                               "\"show all truck events\" or \"what happened at midnight?\".", "help")
        if self.s.last_minute < 0:
            return self._reply("No frames have been processed yet. Press play (or inject a frame) first.", "empty")
        low = q.lower()
        windows, wlabel = parse_windows(q, self.clock)
        zones = []
        for _, z in O.find_zones(low):
            if z not in zones and z != "dock_station":
                zones.append(z)
        flt = O.parse_object_phrase(q)
        sev = next((v for k, v in _SEV_WORDS.items() if re.search(rf"\b{k}\b", low)), None)

        followup = bool(_FOLLOWUP.search(low)) and self.prev["intent"] is not None \
            and not re.search(r"\b(summar|overview|recap)", low)
        if followup:
            if flt.empty() and self.prev["flt"] is not None:
                flt = self.prev["flt"]
            if not zones and self.prev["zones"] and not re.search(r"\b(anywhere|everywhere|whole|all zones)\b", low):
                zones = list(self.prev["zones"])

        intent = self._route(low, flt, windows, zones, sev)
        if followup and intent in ("activity", "search") and self.prev["intent"] in ("alerts", "events", "activity", "count", "status"):
            intent = self.prev["intent"]      # "and after 11pm?" keeps asking the same kind of thing
        fn = getattr(self, f"_a_{intent}")
        res = fn(q, low, flt, windows, wlabel, zones, sev)
        self.prev = {"flt": flt, "intent": intent, "zones": zones}
        res.setdefault("intent", intent)
        res["window"] = wlabel or "whole day"
        return res

    def _route(self, low, flt, windows, zones, sev):
        scoped = bool(windows or zones or not flt.empty())
        if re.search(r"\b(summar|overview|recap|brief me|tl;?dr|big picture)\w*", low) or (
                re.search(r"\bwhat (?:has |had )?happened\b|\bwhat went on\b|\bhow was (?:the|my) (?:day|night)\b", low) and not scoped):
            return "summary"
        if re.search(r"\balerts?\b|\balarms?\b|\bincidents?\b|\bthreats?\b|\bsuspicious\b|\banything wrong\b|\bemergenc|\bdanger", low) \
                or (sev and re.search(r"\b(?:critical|high|warning)\b", low) and not re.search(r"\bhow many\b", low)):
            return "alerts"
        if re.search(r"\b(?:battery|telemetry|altitude|gps|satellite|wind|flight|flew|flights|drone|link quality|signal)\b", low) \
                and flt.empty() and not zones:
            return "drone"
        if re.search(r"\bwhat\b.*\b(objects?|things|items|entities|vehicles|people|animals|cars|trucks)\b.*\b(video|seen|see|saw|detected|spotted|there|present|found|were|visible|today)\b", low) \
                or re.search(r"\b(?:list|inventory)\b.*\b(objects?|things|everything)\b|\bobjects?\b.*\b(?:in the video|in the footage)\b|\bwhat did you (?:see|spot|detect)\b|\bwhat was in the (?:video|footage)\b", low):
            return "inventory"
        if not flt.empty() and re.search(r"\bhow many\b|\bcount\b|\bnumber of\b|\bhow often\b", low):
            return "count"
        if not flt.empty() and re.search(r"\bwhere\b|\blast seen\b|\bstill\b|\bcurrently\b|\bon site\b|\bleft\b|\bleave\b|\bgone\b|\bstatus\b|\bfirst seen\b|\bwhen did\b.*\b(?:arrive|leave|enter|exit|first)", low):
            return "status"
        if not flt.empty():
            return "events"
        if re.search(r"\bhow many\b|\bcount\b|\bnumber of\b", low):
            return "count"
        if windows or zones:
            return "activity"
        return "search"

    # ---------------------------------------------------------------- answers
    def _reply(self, text, intent, results=None, **kw):
        return {"answer": text, "intent": intent, "results": results or [], "engine": "rules", **kw}

    def _log_rows(self, ent_ids=None, windows=None, zones=None, kinds=None, events=None):
        sql, args = "SELECT * FROM logs", []
        where = []
        if ent_ids is not None:
            if not ent_ids:
                return []
            where.append(f"entity_id IN ({','.join('?' * len(ent_ids))})"); args += list(ent_ids)
        ws, wa = _sql_windows(windows or [])
        if ws:
            where.append(ws); args += wa
        if zones:
            where.append(f"zone IN ({','.join('?' * len(zones))})"); args += list(zones)
        if events:
            where.append(f"event IN ({','.join('?' * len(events))})"); args += list(events)
        if where:
            sql += " WHERE " + " AND ".join(where)
        return self.s.store._rows(sql + " ORDER BY minute, id", args)

    def _alert_rows(self, ent_ids=None, windows=None, zones=None, sev=None, category=None):
        sql, args, where = "SELECT * FROM alerts", [], []
        if ent_ids is not None:
            if not ent_ids:
                return []
            where.append(f"entity_id IN ({','.join('?' * len(ent_ids))})"); args += list(ent_ids)
        ws, wa = _sql_windows(windows or [])
        if ws:
            where.append(ws); args += wa
        if zones:
            where.append(f"zone IN ({','.join('?' * len(zones))})"); args += list(zones)
        if sev:
            where.append("severity=?"); args.append(sev)
        if category:
            where.append("category=?"); args.append(category)
        if where:
            sql += " WHERE " + " AND ".join(where)
        return self.s.store._rows(sql + " ORDER BY minute, id", args)

    @staticmethod
    def _rows_to_results(logs=None, alerts=None):
        res = []
        for r in logs or []:
            res.append({"type": "log", "minute": r["minute"], "time": fmt(r["minute"]), "text": r["text"],
                        "frame_id": r["frame_id"], "entity_id": r["entity_id"], "zone": r["zone"]})
        for r in alerts or []:
            res.append({"type": "alert", "minute": r["minute"], "time": fmt(r["minute"]), "text": r["message"],
                        "severity": r["severity"], "frame_id": r["frame_id"], "entity_id": r["entity_id"],
                        "zone": r["zone"], "id": r["id"]})
        res.sort(key=lambda x: (x["minute"], x["type"] != "alert"))
        return res

    def _scope_text(self, wlabel, zones):
        bits = []
        if zones:
            bits.append("at the " + self._zone_label(zones))
        if wlabel:
            bits.append(wlabel)
        return " ".join(bits)

    # -- summary --------------------------------------------------------------------
    def _a_summary(self, q, low, flt, windows, wlabel, zones, sev):
        s = self.summary()
        return self._reply(s["text"], "summary", engine=s["engine"])

    # -- inventory ------------------------------------------------------------------
    def _a_inventory(self, q, low, flt, windows, wlabel, zones, sev):
        ents = self.match_entities(flt) if not flt.empty() else self._entities()
        ws, wa = _sql_windows(windows)
        sql = "SELECT entity_id, COUNT(*) n, MIN(minute) a, MAX(minute) b FROM detections"
        where, args = [], []
        if ws:
            where.append(ws); args += wa
        if zones:
            where.append(f"zone IN ({','.join('?' * len(zones))})"); args += zones
        if where:
            sql += " WHERE " + " AND ".join(where)
        act = {r["entity_id"]: r for r in self.s.store._rows(sql + " GROUP BY entity_id", args)}
        ents = [e for e in ents if e.id in act]
        if not ents:
            return self._reply("I haven't detected any objects" + (f" {self._scope_text(wlabel, zones)}" if wlabel or zones else "")
                               + " yet.", "inventory")
        groups = {"vehicle": [], "person": [], "animal": [], "hazard": [], "object": []}
        for e in ents:
            groups[e.kind].append(e)
        names = {"vehicle": "Vehicles", "person": "People", "animal": "Animals", "hazard": "Hazards and unattended items",
                 "object": "Objects"}
        lines, results = [], []
        for kind in ("vehicle", "person", "animal", "hazard", "object"):
            g = groups[kind]
            if not g:
                continue
            parts = []
            for e in sorted(g, key=lambda x: -act[x.id]["n"]):
                a = act[e.id]
                extra = f", {e.entries} entr{'y' if e.entries == 1 else 'ies'}" if e.entries else ""
                parts.append(f"{e.label} ({a['n']} sighting{'s' if a['n'] != 1 else ''}{extra}, {fmt(a['a'])}–{fmt(a['b'])})")
                results.append({"type": "entity", **e.to_dict(), "sightings_in_scope": a["n"]})
            lines.append(f"{names[kind]} ({len(g)}): " + "; ".join(parts))
        total = len(ents)
        head = f"{total} distinct object{'s' if total != 1 else ''} detected" + (f" {self._scope_text(wlabel, zones)}" if wlabel or zones else " in the video so far") + "."
        return self._reply(head + "\n" + "\n".join(lines), "inventory", results)

    # -- alerts ------------------------------------------------------------------------
    def _a_alerts(self, q, low, flt, windows, wlabel, zones, sev):
        ent_ids = {e.id for e in self.match_entities(flt)} if not flt.empty() else None
        category = "drone" if re.search(r"\b(drone|battery|gps|wind|altitude|geofence)\b", low) else None
        rows = self._alert_rows(ent_ids, windows, zones, sev, category)
        scope = self._scope_text(wlabel, zones)
        if not rows:
            return self._reply(f"No {sev + ' ' if sev else ''}alerts" + (f" {scope}" if scope else "") + " so far.", "alerts")
        counts = {}
        for r in rows:
            counts[r["severity"]] = counts.get(r["severity"], 0) + 1
        breakdown = ", ".join(f"{counts[k]} {k}" for k in ("critical", "high", "warning", "info") if k in counts)
        lines = [f"[{r['severity'].upper()}] {fmt(r['minute'])} {r['message']}" for r in rows[-14:]]
        more = f"\n(+{len(rows) - 14} earlier alerts, all listed on the right)" if len(rows) > 14 else ""
        head = f"{len(rows)} alert{'s' if len(rows) != 1 else ''}" + (f" {scope}" if scope else "") + f": {breakdown}."
        return self._reply(head + "\n" + "\n".join(lines) + more, "alerts", self._rows_to_results(alerts=rows))

    # -- status / where ----------------------------------------------------------------------
    def _a_status(self, q, low, flt, windows, wlabel, zones, sev):
        ents = self.match_entities(flt)
        if not ents:
            return self._reply(f"I haven't seen anything matching \"{self._topic(q, flt)}\" yet.", "status")
        lines, results = [], []
        for e in ents[:8]:
            where = config.ZONE_BY_ID[e.zone].name.lower() if e.zone in config.ZONE_BY_ID else "the property"
            st = {"on_site": "is on site", "off_site": "has left the property", "unknown": "status unknown"}[e.status]
            ent = f" It entered {e.entries} time{'s' if e.entries != 1 else ''}." if e.entries else ""
            ex = f" It left {e.exits} time{'s' if e.exits != 1 else ''}." if e.exits else ""
            lines.append(f"{e.label} was first seen at {fmt(e.first_seen)} and last seen at {fmt(e.last_seen)} at the {where}; it {st}.{ent}{ex}")
            results.append({"type": "entity", **e.to_dict()})
        logs = self._log_rows({e.id for e in ents[:8]}, windows, zones)
        return self._reply("\n".join(lines), "status", results + self._rows_to_results(logs=logs[-6:]))

    # -- counts ---------------------------------------------------------------------------------
    def _a_count(self, q, low, flt, windows, wlabel, zones, sev):
        scope = self._scope_text(wlabel, zones)
        if flt.empty():
            c = self.s.store.counts()
            return self._reply(f"{c['frames']} frames, {c['logs']} log events and {c['alerts']} alerts so far; "
                               f"{len(self._entities())} distinct objects tracked.", "count")
        ents = self.match_entities(flt)
        if not ents:
            return self._reply(f"I haven't seen anything matching \"{self._topic(q, flt)}\" yet.", "count")
        topic = ents[0].label if len(ents) == 1 else self._topic(q, flt)
        if re.search(r"\b(enter|entered|entries|come|came|visit|visits|arriv|times|often)\w*", low):
            logs = self._log_rows({e.id for e in ents}, windows, zones, events=["entered"])
            n = len(logs)
            if n == 0:
                # fall back to runs: distinct stretches the object was seen
                logs = self._log_rows({e.id for e in ents}, windows, zones, events=["spotted"])
                return self._reply(f"No property entries were logged for {topic}; it was spotted {len(logs)} time(s)"
                                   + (f" {scope}" if scope else "") + ".", "count", self._rows_to_results(logs=logs))
            times = ", ".join(fmt(r["minute"]) for r in logs)
            return self._reply(f"{topic[0].upper() + topic[1:]} entered the property {n} time{'s' if n != 1 else ''}"
                               + (f" {scope}" if scope else "") + f" ({times}).", "count", self._rows_to_results(logs=logs))
        ids = {e.id for e in ents}
        if windows or zones:
            ws, wa = _sql_windows(windows)
            sql, args = "SELECT DISTINCT entity_id FROM detections WHERE entity_id IN (%s)" % ",".join("?" * len(ids)), list(ids)
            if ws:
                sql += " AND " + ws; args += wa
            if zones:
                sql += f" AND zone IN ({','.join('?' * len(zones))})"; args += zones
            ids = {r["entity_id"] for r in self.s.store._rows(sql, args)}
            ents = [e for e in ents if e.id in ids]
        names = "; ".join(e.label for e in ents)
        return self._reply(f"{len(ents)} distinct {topic}" + (f" {scope}" if scope else "") + (f": {names}." if ents else "."),
                           "count", [{"type": "entity", **e.to_dict()} for e in ents])

    # -- drone -------------------------------------------------------------------------------------
    def _a_drone(self, q, low, flt, windows, wlabel, zones, sev):
        tel = self.s.store.telemetry(*(windows[0] if windows else (None, None)))
        if not tel:
            return self._reply("No telemetry received yet.", "drone")
        last = tel[-1]
        flights = self.s.flight
        airborne = [t for t in tel if t["status"] != "docked"]
        low_bat = min((t["battery"] for t in airborne), default=last["battery"])
        z = config.ZONE_BY_ID.get(last["zone"])
        txt = (f"Latest telemetry ({fmt(last['minute'])}): {last['status']}, "
               f"{'at the ' + z.name.lower() if z else 'unknown position'}, altitude {last['alt']:.0f} m, "
               f"battery {last['battery']:.0f}%, GPS {last['sats']} satellites, link {last['link']:.0f}%, wind {last['wind']:.1f} m/s. "
               f"{flights} flight{'s' if flights != 1 else ''} so far, {len(airborne)} minutes airborne, lowest battery {low_bat:.0f}%.")
        drone_alerts = self._alert_rows(windows=windows, category="drone")
        if drone_alerts:
            txt += f" Drone alerts: " + "; ".join(f"{fmt(a['minute'])} {a['title'].lower()}" for a in drone_alerts[-4:]) + "."
        return self._reply(txt, "drone", self._rows_to_results(alerts=drone_alerts))

    # -- events (object-centric) -------------------------------------------------------------------------
    def _a_events(self, q, low, flt, windows, wlabel, zones, sev):
        ents = self.match_entities(flt)
        topic = self._topic(q, flt)
        scope = self._scope_text(wlabel, zones)
        if not ents:
            return self._reply(f"No events for \"{topic}\" so far. Nothing matching that has been detected.", "events")
        ids = {e.id for e in ents}
        logs = self._log_rows(ids, windows, zones)
        alerts = self._alert_rows(ids, windows, zones)
        if not logs and not alerts:
            name = ents[0].label if len(ents) == 1 else topic
            return self._reply(f"No events for {name}" + (f" {scope}" if scope else " so far") + ".", "events")
        shown = logs[:16]
        lines = [r["text"] for r in shown]
        more = f"\n(+{len(logs) - 16} more events, see the list on the right)" if len(logs) > 16 else ""
        who = ents[0].label if len(ents) == 1 else f"{len(ents)} objects"
        head = f"{len(logs)} event{'s' if len(logs) != 1 else ''} for {who if len(ents) == 1 else topic}" + (f" {scope}" if scope else "")
        if alerts:
            top = max(alerts, key=lambda a: RANK[a["severity"]])
            head += f", with {len(alerts)} alert{'s' if len(alerts) != 1 else ''} (highest: {top['severity']})"
        return self._reply(head + ".\n" + "\n".join(lines) + more, "events", self._rows_to_results(logs, alerts))

    # -- activity in a window / zone ------------------------------------------------------------------------------
    def _a_activity(self, q, low, flt, windows, wlabel, zones, sev):
        logs = self._log_rows(None, windows, zones)
        alerts = self._alert_rows(None, windows, zones)
        scope = self._scope_text(wlabel, zones) or "in the video"
        if not logs and not alerts:
            frames = self.s.store.frames(*(windows[0] if windows else (None, None)), limit=2000)
            if zones:
                frames = [f for f in frames if f["zone"] in zones]
            return self._reply(f"Nothing notable was logged {scope}" + (f" ({len(frames)} frames reviewed, all clear)." if frames else "."), "activity")
        shown = logs[:14]
        lines = [r["text"] for r in shown]
        more = f"\n(+{len(logs) - 14} more)" if len(logs) > 14 else ""
        head = f"{len(logs)} event{'s' if len(logs) != 1 else ''} and {len(alerts)} alert{'s' if len(alerts) != 1 else ''} {scope}."
        if alerts:
            top = max(alerts, key=lambda a: RANK[a["severity"]])
            head += f" Most serious: {top['message']}"
        return self._reply(head + "\n" + "\n".join(lines) + more, "activity", self._rows_to_results(logs, alerts))

    # -- free-text search --------------------------------------------------------------------------------------------
    def _a_search(self, q, low, flt, windows, wlabel, zones, sev):
        ids = self.s.store.fts(" ".join(w for w in re.findall(r"[a-z0-9]+", low) if w not in O._STOP and len(w) > 2), limit=60)
        if ids:
            frames = [self.s.store.frame(i) for i in ids[:12]]
            lines = [f"{fmt(f['minute'])}  {f['text']}" for f in frames if f]
            res = [{"type": "frame", "minute": f["minute"], "time": fmt(f["minute"]), "text": f["text"], "frame_id": f["id"]} for f in frames if f]
            return self._reply(f"{len(ids)} matching frame{'s' if len(ids) != 1 else ''} in the index:\n" + "\n".join(lines), "search", res)
        # nothing structured matched -> let the LLM (if configured) reason over the logs
        if self.llm.available:
            ctx = "\n".join(r["text"] for r in self._log_rows()[-120:]) + "\n" + "\n".join(
                f"[{a['severity']}] {a['message']}" for a in self._alert_rows()[-40:])
            ans = self.llm.answer(q, ctx)
            if ans:
                return self._reply(ans, "llm", engine="llm")
        return self._reply("I couldn't find that in the index. Try an object (\"blue truck\", \"people\"), a place "
                           "(\"rear fence\"), a time (\"at 23:00\") or ask for \"alerts\".", "search")

    # ---------------------------------------------------------------------------- summary
    def facts(self):
        st = self.s.store
        counts = st.counts()
        frames = st.frames(limit=100000)
        ents = self._entities()
        alerts = st.alerts(limit=10000)
        return counts, frames, ents, alerts

    def summary(self) -> dict:
        counts, frames, ents, alerts = self.facts()
        if not frames:
            return {"text": "No frames processed yet.", "engine": "rules"}
        veh = [e for e in ents if e.kind == "vehicle" and e.role != "emergency"]
        ppl = [e for e in ents if e.kind == "person"]
        sec = [a for a in alerts if a["category"] != "drone"]
        by_sev = {}
        for a in alerts:
            by_sev[a["severity"]] = by_sev.get(a["severity"], 0) + 1
        start, end = frames[0]["minute"], frames[-1]["minute"]
        lead = f"{fmt(start)}–{fmt(end)}: {counts['frames']} frames, {len(veh)} vehicle{'s' if len(veh) != 1 else ''} and {len(ppl)} {'person' if len(ppl) == 1 else 'people'} seen"
        if not sec:
            text = lead + (f", and {len(alerts)} drone alert(s)" if alerts else ", no security alerts: all clear") + "."
        else:
            # one narrative per entity/incident: its distinct high-severity alerts in time order
            groups = {}
            for a in sec:
                if RANK[a["severity"]] < RANK["high"]:
                    continue
                key = a["entity_id"] or f"{a['rule_id']}:{a['zone']}"
                groups.setdefault(key, []).append(a)
            if not groups:
                groups = {a["id"]: [a] for a in sorted(sec, key=lambda a: -RANK[a["severity"]])[:2]}
            ranked = sorted(groups.values(), key=lambda g: (-max(RANK[a["severity"]] for a in g), -len(g), g[0]["minute"]))
            parts = []
            for gi, g in enumerate(ranked[:3]):
                seen_keys, items = set(), []
                for a in sorted(g, key=lambda a: (-RANK[a["severity"]], _prio(a["rule_id"]), a["minute"])):
                    key = (a["rule_id"], a["zone"])
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    items.append(a)
                items = sorted(items[: (3 if gi == 0 else 2 if gi == 1 else 1)], key=lambda a: a["minute"])
                ent = self.s.tracker.entities.get(items[0]["entity_id"]) if items[0]["entity_id"] else None
                if len(items) == 1 or ent is None:
                    parts.append(items[0]["message"].rstrip(". "))
                else:
                    rest = []
                    for a in items:
                        m = a["message"].rstrip(". ")
                        rest.append(m[len(ent.label):].strip() if m.startswith(ent.label) else m)
                    parts.append(f"{ent.label} ({'; '.join(rest)})")
            crit = by_sev.get("critical", 0)
            tail = f" ({len(sec)} security alert{'s' if len(sec) != 1 else ''}" + (f", {crit} critical" if crit else "") + ")"
            text = lead + f"; most serious: {', '.join(parts)}{tail}."
        engine = "rules"
        if self.llm.available:
            polished = self.llm.polish_summary(
                "\n".join(a["message"] for a in sorted(alerts, key=lambda a: -RANK[a["severity"]])[:12]) + "\n" + lead, text)
            if polished:
                text, engine = polished, "llm"
        return {"text": text, "engine": engine}
