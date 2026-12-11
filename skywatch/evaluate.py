"""Measure the system against evalset.py. Run: python -m skywatch.evaluate"""
from __future__ import annotations

import time

from . import config
from .config import RANK
from .detector import detect
from .evalset import FRAME_CASES, SCENARIO_CASES
from .pipeline import Session


def _match(exp, dets, used):
    for i, d in enumerate(dets):
        if i in used or d.kind != exp["kind"] or d.type != exp["type"]:
            continue
        return i
    return None


def _attr_ok(exp, d):
    bad = []
    if "zone" in exp and d.zone != exp["zone"]:
        bad.append(f"zone {d.zone} not {exp['zone']}")
    if "role" in exp and d.role != exp["role"]:
        bad.append(f"role {d.role} not {exp['role']}")
    if "activity" in exp and exp["activity"] not in d.activities:
        bad.append(f"activity {d.activities or 'none'} lacks {exp['activity']}")
    if "plate" in exp and d.plate != exp["plate"]:
        bad.append(f"plate {d.plate} not {exp['plate']}")
    if "count" in exp and d.count != exp["count"]:
        bad.append(f"count {d.count} not {exp['count']}")
    return bad


def eval_frames():
    cases, tp = [], 0
    n_exp = n_got = 0
    attr = {"zone": [0, 0], "role": [0, 0], "activity": [0, 0], "plate": [0, 0], "count": [0, 0]}
    t0 = time.perf_counter()
    for c in FRAME_CASES:
        dets = detect(c["text"])
        used, missing, wrong = set(), [], []
        for exp in c["expect"]:
            n_exp += 1
            i = _match(exp, dets, used)
            if i is None:
                missing.append(f"{exp['kind']}/{exp['type']}")
                continue
            used.add(i)
            tp += 1
            for k in attr:
                if k in exp:
                    attr[k][1] += 1
                    attr[k][0] += 0 if any(b.startswith(k) for b in _attr_ok(exp, dets[i])) else 1
            wrong += _attr_ok(exp, dets[i])
        extra = [f"{d.kind}/{d.type} ({d.label})" for i, d in enumerate(dets) if i not in used]
        n_got += len(dets)
        ok = not missing and not extra and not wrong
        cases.append(dict(text=c["text"], tags=c["tags"], ok=ok, missing=missing, extra=extra, wrong=wrong,
                          got=[f"{d.label} @ {d.zone or '?'}" for d in dets]))
    ms = (time.perf_counter() - t0) * 1000
    prec = tp / n_got if n_got else 1.0
    rec = tp / n_exp if n_exp else 1.0
    tags = {}
    for c in cases:
        for tg in c["tags"]:
            a = tags.setdefault(tg, [0, 0])
            a[0] += c["ok"]
            a[1] += 1
    return dict(
        cases=cases,
        metrics=dict(cases=len(cases), passed=sum(c["ok"] for c in cases), pass_rate=sum(c["ok"] for c in cases) / len(cases),
                     precision=prec, recall=rec, f1=(2 * prec * rec / (prec + rec)) if prec + rec else 0.0,
                     attribute_accuracy={k: (v[0] / v[1] if v[1] else None) for k, v in attr.items()},
                     ms_per_caption=ms / len(cases)),
        by_tag={k: dict(passed=v[0], total=v[1]) for k, v in sorted(tags.items())})


def eval_alerts():
    cases, tp, fp, fn = [], 0, 0, 0
    for sc in SCENARIO_CASES:
        s = Session()
        got = []
        for f in sc["frames"]:
            r = s.ingest(config.parse_hhmm(f["t"]), text=f["text"], location=f["loc"],
                         telemetry=({**dict(x=0, y=0, alt=30, speed=5, heading=0, battery=90, sats=14, link=90, wind=3, status="airborne"), **f["tel"]} if f["tel"] else None))
            got += [(f["t"], a["rule_id"], a["severity"]) for a in r["alerts"]]
        want = [(e["t"], e["rule"], e["sev"]) for e in sc["expect"]]
        matched = [w for w in want if w in got]
        missing = [w for w in want if w not in got]
        extra = [g for g in got if g not in want]
        tp += len(matched); fn += len(missing); fp += len(extra)
        cases.append(dict(name=sc["name"], tags=sc["tags"], ok=not missing and not extra,
                          want=[f"{t} {r} {s_}" for t, r, s_ in want], got=[f"{t} {r} {s_}" for t, r, s_ in got],
                          missing=[f"{t} {r} {s_}" for t, r, s_ in missing], extra=[f"{t} {r} {s_}" for t, r, s_ in extra]))
    prec = tp / (tp + fp) if tp + fp else 1.0
    rec = tp / (tp + fn) if tp + fn else 1.0
    return dict(cases=cases, metrics=dict(cases=len(cases), passed=sum(c["ok"] for c in cases), pass_rate=sum(c["ok"] for c in cases) / len(cases),
                                          precision=prec, recall=rec, f1=(2 * prec * rec / (prec + rec)) if prec + rec else 0.0))


_CACHE = {}


def run(cached=True):
    if cached and "r" in _CACHE:
        return _CACHE["r"]
    r = dict(frames=eval_frames(), alerts=eval_alerts())
    _CACHE["r"] = r
    return r


if __name__ == "__main__":
    r = run(False)
    for part in ("frames", "alerts"):
        m = r[part]["metrics"]
        print(f"\n{part.upper()}: {m['passed']}/{m['cases']} cases pass, precision {m['precision']:.2f}, recall {m['recall']:.2f}, F1 {m['f1']:.2f}")
        if part == "frames":
            print("  attribute accuracy:", {k: (round(v, 2) if v is not None else None) for k, v in m["attribute_accuracy"].items()}, f"| {m['ms_per_caption']:.2f} ms/caption")
            print("  by tag:", {k: f"{v['passed']}/{v['total']}" for k, v in r[part]["by_tag"].items()})
        for c in r[part]["cases"]:
            if not c["ok"]:
                label = c.get("text") or c.get("name")
                print(f"  FAIL {label!r}\n       missing={c['missing']} extra={c['extra']} wrong={c.get('wrong', [])} got={c.get('got')}")
