"""Frame detector: reads a frame description and returns structured detections.

In the prototype frames arrive as text ("Frame 12: blue Ford F150 enters through
main gate"). The detector is deliberately an adapter: a VLM captioner could
produce the same sentences from real video and everything downstream stays
unchanged.
"""
from __future__ import annotations

import difflib
import re

from . import config, ontology as O
from .models import Detection

_TOKEN = re.compile(r"[a-z0-9]+(?:[-'][a-z0-9]+)*")
_FRAME_PREFIX = re.compile(r"^\s*frame\s*#?\d*\s*[:\-–]\s*", re.I)
_SPLIT = re.compile(r"[.;!?\n]+|,?\s+\b(?:but|while|however)\b\s+", re.I)
_NEGATIVE = re.compile(
    r"\b(?:no longer|isn't|aren't)\b|\bnot\s+(?:visible|seen|present|detected)\b|\bout of (?:view|frame|sight)\b"
    r"|\bnothing\b|\bnobody\b|\bno\s+(?:one|activity|people|person|vehicles?|movement|threats?|signs?|"
    r"smoke|fire|flames?|intruders?|animals?)\b|\b(?:all clear|clear of)\b|\bunoccupied\b|\bempty\b|\bquiet\b")
_ATTR_ONLY = [
    ("face_covered", re.compile(r"\bface\s+(?:partly\s+|partially\s+|fully\s+)?(?:covered|hidden|obscured)|\bwearing\s+(?:a\s+)?mask|\bmasked\b|\bbalaclava\b")),
    ("hooded", re.compile(r"\bhood(?:ie|ed)?\b")),
    ("hi_vis", re.compile(r"\bhi-?vis\b|\bhigh-?vis\b|\breflective\s+vest|\bsafety\s+vest")),
]


def _vocab():
    words = set(O.VEHICLE_NOUNS) | set(O.PERSON_NOUNS) | set(O.ANIMALS) | O.MAKES | O.COLORS
    for z in config.ZONES:
        for alias in z.aliases:
            words |= set(alias.split())
    words |= {"loitering", "climbing", "running", "walking", "standing", "unloading", "patrolling", "tampering", "entering",
              "leaving", "parked", "lying", "collapsed", "injured", "unattended", "abandoned", "backpack", "ladder",
              "hoodie", "flames", "smoke", "security", "delivery", "uniform", "crowbar", "stationary", "approaching"}
    return {w for w in words if w.isalpha() and len(w) >= 5}


_CANDIDATES = sorted(_vocab())
_KNOWN = set(_CANDIDATES) | {"garbage", "package", "packages", "parcel", "passing", "visible", "building", "buildings",
                              "vehicles", "storage", "yard", "ground", "drone", "camera", "driver", "inside", "outside"}


def normalize(text: str) -> str:
    """Repair small caption typos ('loiterng', 'vehcile', 'gaurd') by snapping unknown words to the
    nearest known word. Conservative: only near-identical matches, and never touches known words."""
    def fix(m):
        w = m.group(0)
        lw = w.lower()
        if len(lw) < 5 or lw in _KNOWN or lw in O.COLORS:
            return w
        if len(lw) == 5:       # short words: transpositions ("gaurd") or one dropped letter ("persn")
            for c in _CANDIDATES:
                if len(c) == 5 and c[0] == lw[0] and sorted(c) == sorted(lw):
                    return c
            near = [c for c in _CANDIDATES if c[0] == lw[0] and abs(len(c) - 5) <= 1]
            best = difflib.get_close_matches(lw, near, n=1, cutoff=0.88)
            return best[0] if best else w
        best = difflib.get_close_matches(lw, _CANDIDATES, n=1, cutoff=0.84)
        return best[0] if best else w
    return re.sub(r"[A-Za-z]+", fix, text)


def detect(text: str, default_zone=None):
    """Return a list[Detection] for one frame description."""
    text = normalize(_FRAME_PREFIX.sub("", (text or "")[:1200]).strip())
    detections: list[Detection] = []
    prev_zone = None
    for clause, zone0 in _clauses_with_zones(text):
        low = clause.lower()
        zone = zone0 or default_zone or prev_zone
        if _NEGATIVE.search(low):
            continue
        found = []
        found += _vehicles(clause, low)
        found += _people(clause, low)
        found += _animals(clause, low)
        found += _hazards(clause, low)
        if any(d.kind == "person" for d in found):
            found = [d for d in found if d.kind != "object"]   # a carried tool belongs to the person
        if not found:
            # attribute-only clause ("Face partly covered.") describes the previous person
            people = [d for d in detections if d.kind == "person"]
            if people:
                for attr, rx in _ATTR_ONLY:
                    if rx.search(low) and attr not in people[-1].attrs:
                        people[-1].attrs.append(attr)
                for m in O.TOOL_RE.finditer(low):
                    tag = f"tool:{m.group(1)}"
                    if tag not in people[-1].attrs:
                        people[-1].attrs.append(tag)
            continue
        acts = O.find_activities(O.mask_zones(low))
        for d in found:
            d.zone = zone
            d.text = clause
            if d.kind in ("person", "vehicle", "animal"):
                d.activities = list(acts)
                d.activity = O.primary_activity(acts)
        detections.extend(found)
        if zone:
            prev_zone = zone
    return _dedupe(detections)


def _clauses_with_zones(text):
    """Clauses of the frame with the zone each is about. A clause that names no place borrows the
    previous clause's zone, else the next one's, within the same sentence ("Dog and a person near the
    loading dock" puts both at the loading dock)."""
    out = []
    for sent in re.split(r"[.;!?\n]+", text):
        clauses = [c.strip() for c in _split_clauses(sent) if c.strip()]
        zones = [O.pick_zone(c.lower()) for c in clauses]
        for i, z in enumerate(zones):
            if z is None:
                zones[i] = next((q for q in reversed(zones[:i]) if q), None) or next((q for q in zones[i + 1:] if q), None)
        out += list(zip(clauses, zones))
    return out


def _split_clauses(text):
    out = []
    for part in _SPLIT.split(text):
        if not part:
            continue
        # split "X and Y" only when both halves mention an entity
        pieces = re.split(r"\s+and\s+", part)
        if len(pieces) > 1:
            merged, cur = [], pieces[0]
            for nxt in pieces[1:]:
                if _has_entity(cur) and _has_entity(nxt):
                    merged.append(cur)
                    cur = nxt
                else:
                    cur = cur + " and " + nxt
            merged.append(cur)
            out.extend(merged)
        else:
            out.append(part)
    return out


def _has_entity(s):
    toks = _TOKEN.findall(s.lower())
    if any(t in O.VEHICLE_NOUNS or t in O.PERSON_NOUNS or t in O.ANIMALS or t in O.UNIQUE_MODELS or t in O.MAKES for t in toks):
        return True
    low = s.lower()
    return any(re.search(p, low) for _, _, p in O.HAZARD_PATTERNS) or bool(O.UNATTENDED_RE.search(low))


# --- vehicles ------------------------------------------------------------------
def _vehicles(clause, low):
    tokens = _TOKEN.findall(low)
    n = len(tokens)
    out, i = [], 0
    for phrase in O.EMERGENCY_PHRASES:
        if phrase in low:
            label = phrase.title()
            out.append(Detection(kind="vehicle", type="emergency", label=label, role="emergency"))
            return out + _plain_vehicles(tokens, clause, low, skip_words=set(phrase.split()))
    return _plain_vehicles(tokens, clause, low, skip_words=set())


def _plain_vehicles(tokens, clause, low, skip_words):
    n = len(tokens)
    out, i = [], 0
    plate = O.find_plate(clause)
    while i < n:
        t = tokens[i]
        if t in skip_words:
            i += 1
            continue
        is_head = (t in O.VEHICLE_NOUNS or t in O.UNIQUE_MODELS
                   or (t in O.MODEL_TYPES and i > 0 and tokens[i - 1] in O.MAKES)
                   or (t in O.MAKES and not (i + 1 < n and (tokens[i + 1] in O.MODEL_TYPES or tokens[i + 1] in O.VEHICLE_NOUNS))))
        if t == "bike" and "bicycle" in tokens:
            is_head = False
        if not is_head:
            i += 1
            continue
        # absorb adjacent heads ("f150 pickup")
        j = i + 1
        while j < n and (tokens[j] in O.VEHICLE_NOUNS or (tokens[j] in O.MODEL_TYPES and tokens[j - 1] in O.MAKES)):
            j += 1
        head_tokens = tokens[i:j]
        # modifiers to the left
        color = make = model = None
        k = i - 1
        count = 1
        while k >= 0 and i - k <= 5:
            w = tokens[k]
            if w in O.COLORS:
                color = color or ("grey" if w == "gray" else w)
            elif w in O.MAKES:
                make = make or w
            elif w in O.MODEL_TYPES and k + 1 <= i:
                model = model or w
            elif w in O.FILLER_ADJ:
                pass
            elif w in O.NUM_WORDS or w.isdigit():
                count = O.NUM_WORDS.get(w, int(w) if w.isdigit() else 1)
                break
            else:
                break
            k -= 1
        first = head_tokens[0]
        if first in O.MAKES:
            make = make or first
        if first in O.MODEL_TYPES and not model:
            model = first
        if make is None:
            for h in head_tokens:
                if h in O.MAKES:
                    make = h
        vtype = (O.MODEL_TYPES.get(model) if model else None) or O.VEHICLE_NOUNS.get(first) \
            or next((O.VEHICLE_NOUNS[h] for h in head_tokens if h in O.VEHICLE_NOUNS), None) or "vehicle"
        if first in O.PLURAL_NOUNS and count == 1:
            count = 2
        role = "unknown"
        if plate and plate in config.AUTHORIZED_PLATES:
            role = "authorized"
        elif re.search(r"\b(?:security patrol|company|staff)\s+(?:vehicle|car|van|truck|jeep)|patrol (?:vehicle|car)", low):
            role = "authorized"
        if vtype == "emergency":
            role = "emergency"
        make_d = make.title() if make else None
        model_d = None
        if model:
            model_d = model.replace("-", "").upper() if any(c.isdigit() for c in model) else model.title()
        label = " ".join(x for x in [color.title() if color else None, make_d, model_d] if x)
        if not model_d:
            noun = vtype if vtype != "vehicle" else "vehicle"
            label = (label + " " + noun).strip() if label else noun.title()
        if not label:
            label = vtype.title()
        label = label[0].upper() + label[1:]
        if count > 1:
            label = f"{count} {vtype}s" if not color else f"{count} {color} {vtype}s"
        out.append(Detection(kind="vehicle", type=vtype, label=label, color=color, make=make_d,
                             model=model_d, plate=plate, role=role, count=count))
        i = j
    return out


# --- people ---------------------------------------------------------------------
def _people(clause, low):
    tokens = _TOKEN.findall(low)
    n = len(tokens)
    out = []
    for i, t in enumerate(tokens):
        if t not in O.PERSON_NOUNS:
            continue
        if t == "driver" and i + 1 < n and tokens[i + 1] in ("truck",):
            continue
        if t == "group" and not (i + 1 < n and tokens[i + 1] == "of"):
            continue
        role = O.PERSON_NOUNS[t]
        prev = tokens[i - 1] if i > 0 else ""
        prev2 = tokens[i - 2] if i > 1 else ""
        if prev == "security" or (prev in ("officer", "personnel") and prev2 == "security"):
            role = "guard"
        if prev == "delivery" or prev2 == "delivery" or t == "courier":
            role = "delivery"
        if prev == "police" or t == "police":
            role = "emergency"
        if t == "police" and i + 1 < n and tokens[i + 1] in ("car", "van", "vehicle", "jeep"):
            continue
        count = 1
        if i > 0 and (prev in O.NUM_WORDS and prev not in ("a", "an") or prev.isdigit()):
            count = O.NUM_WORDS.get(prev, int(prev) if prev.isdigit() else 1)
        elif t in O.PERSON_PLURAL:
            count = 2
        if t == "group" and i + 2 < n:
            nxt = tokens[i + 2]
            count = O.NUM_WORDS.get(nxt, int(nxt) if nxt.isdigit() else 3)
        label_base = O.PERSON_LABEL_OVERRIDE.get(t) or O.PERSON_LABELS.get(role, "Person")
        descriptor, garments, colors, attrs = _describe(tokens, low)
        if role == "unknown" and t in ("worker",):
            role = "staff"
        if "hi_vis" in attrs and role == "unknown":
            role = "staff"
        label = label_base
        if count > 1:
            label = f"{count} people" if role == "unknown" else f"{count} {label_base.lower()}s"
        if descriptor and role in ("unknown", "staff", "suspect", "visitor", "delivery") and count == 1:
            label = f"{label_base} in {descriptor}"
        out.append(Detection(kind="person", type="person", label=label, role=role, descriptor=descriptor,
                             garments=tuple(sorted(garments)), attrs=attrs, count=count))
        break  # one person-group per clause keeps identity simple
    return out


def _describe(tokens, low):
    garments, colors, attrs = set(), [], []
    descriptor = None
    for i, t in enumerate(tokens):
        if t in O.GARMENTS or t in ("hood",):
            g = "hoodie" if t in ("hoodie", "hood", "sweatshirt") else t
            garments.add(g)
            col = None
            if i > 0 and tokens[i - 1] in O.GARMENT_COLORS | {"hi-vis"}:
                col = tokens[i - 1]
            elif i > 1 and tokens[i - 2] in O.GARMENT_COLORS:
                col = tokens[i - 2]
            if col:
                colors.append(col)
            cand = f"{col} {g}".strip() if col else g
            if t == "vest" and ("hi-vis" in tokens or "high-vis" in tokens or "reflective" in tokens or "safety" in tokens):
                cand = "hi-vis vest"
            if descriptor is None or len(cand) > len(descriptor):
                descriptor = cand
    if "hooded" in tokens and not garments:
        garments.add("hoodie")
        descriptor = "hoodie"
    for attr, rx in _ATTR_ONLY:
        if rx.search(low):
            attrs.append(attr)
    if "uniform" in tokens:
        attrs.append("uniform")
    for m in O.TOOL_RE.finditer(low):
        attrs.append(f"tool:{m.group(1)}")
    for m in re.finditer(r"\b(backpack|bag)\b", low):
        attrs.append(m.group(1))
    return descriptor, garments, colors, attrs


# --- animals / hazards ------------------------------------------------------------
def _animals(clause, low):
    tokens = _TOKEN.findall(low)
    for i, t in enumerate(tokens):
        if t in O.ANIMALS:
            typ = O.ANIMALS[t]
            label = ("Stray " if "stray" in tokens else "") + typ
            count = 2 if t in O.ANIMAL_PLURAL else 1
            if i > 0 and tokens[i - 1] in O.NUM_WORDS and tokens[i - 1] not in ("a", "an"):
                count = O.NUM_WORDS[tokens[i - 1]]
            return [Detection(kind="animal", type=typ, label=label[0].upper() + label[1:], count=count)]
    return []


def _hazards(clause, low):
    out = []
    m = O.UNATTENDED_RE.search(low)
    if m:
        obj = m.group("obj1") or m.group("obj2")
        color = next((w for w in _TOKEN.findall(low) if w in O.COLORS), None)
        label = f"Unattended {color + ' ' if color else ''}{obj}"
        out.append(Detection(kind="hazard", type="unattended_object", label=label, color=color,
                             attrs=[obj]))
    for typ, label, pat in O.HAZARD_PATTERNS:
        m = re.search(pat, low)
        if not m:
            continue
        if typ == "open_entry":
            thing = re.search(r"(garage door|roller door|dock door|shutter|gate|door)", m.group(0))
            label = f"{thing.group(1).capitalize()} open" if thing else label
        out.append(Detection(kind="hazard", type=typ, label=label))
    if not out:
        for m in O.TOOL_RE.finditer(low):
            out.append(Detection(kind="object", type=m.group(1).replace(" ", "_"), label=m.group(1).capitalize(),
                                 attrs=[f"tool:{m.group(1)}"]))
            break
    # 'smoke' next to 'fire/flames' in one clause -> keep both; fire outranks smoke later
    return out


def _dedupe(dets):
    """Same (kind,type,label,zone) twice in one frame -> keep the richer one."""
    seen, out = {}, []
    for d in dets:
        key = (d.kind, d.type, d.label, d.zone)
        if key in seen:
            prev = seen[key]
            prev.activities = sorted(set(prev.activities) | set(d.activities))
            prev.activity = O.primary_activity(prev.activities) or prev.activity
            continue
        seen[key] = d
        out.append(d)
    return out
