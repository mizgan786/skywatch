"""Shared vocabulary: what the agent knows how to recognise.

The detector uses it to read frame descriptions; the index and the Q&A agent
use it to expand queries ("pickup" -> truck, "people" -> person).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import config

COLORS = {"black", "white", "red", "blue", "green", "yellow", "silver", "grey", "gray", "orange",
          "brown", "maroon", "beige", "golden", "dark"}
GARMENT_COLORS = COLORS | {"light", "navy", "khaki", "reflective"}

# --- vehicles --------------------------------------------------------------
VEHICLE_NOUNS = {
    "truck": "truck", "trucks": "truck", "pickup": "truck", "pickups": "truck", "pick-up": "truck",
    "lorry": "truck", "lorries": "truck", "tempo": "truck",
    "van": "van", "vans": "van", "minivan": "van",
    "car": "car", "cars": "car", "sedan": "car", "hatchback": "car", "suv": "car", "jeep": "car",
    "taxi": "car", "cab": "car",
    "motorcycle": "motorcycle", "motorbike": "motorcycle", "scooter": "motorcycle", "bike": "motorcycle",
    "motorcycles": "motorcycle", "bikes": "motorcycle",
    "bicycle": "bicycle", "bicycles": "bicycle",
    "bus": "bus", "buses": "bus", "forklift": "forklift", "tractor": "tractor",
    "ambulance": "emergency", "vehicle": "vehicle", "vehicles": "vehicle",
}
PLURAL_NOUNS = {"trucks", "pickups", "lorries", "vans", "cars", "motorcycles", "bikes", "bicycles",
                "buses", "vehicles"}
MODEL_TYPES = {"f150": "truck", "f-150": "truck", "hilux": "truck", "ace": "truck", "innova": "car",
               "bolero": "car", "swift": "car", "fortuner": "car", "creta": "car", "civic": "car",
               "camry": "car"}
UNIQUE_MODELS = {"f150", "f-150", "hilux", "innova", "bolero", "fortuner", "creta", "camry"}
MAKES = {"ford", "toyota", "tata", "mahindra", "maruti", "suzuki", "honda", "hyundai", "bmw",
         "mercedes", "volvo", "isuzu", "nissan", "chevrolet", "tesla", "kia", "audi", "volkswagen",
         "renault", "scania", "eicher"}
FILLER_ADJ = {"old", "new", "large", "small", "big", "unknown", "unmarked", "unfamiliar", "delivery",
              "cargo", "suspicious", "unidentified", "unregistered", "company"}
EMERGENCY_PHRASES = ("fire truck", "fire engine", "police car", "police van", "police vehicle",
                     "police jeep")

# --- people ----------------------------------------------------------------
PERSON_NOUNS = {
    "person": "unknown", "people": "unknown", "persons": "unknown", "individual": "unknown",
    "individuals": "unknown", "figure": "unknown", "someone": "unknown", "man": "unknown",
    "men": "unknown", "woman": "unknown", "women": "unknown", "guy": "unknown", "pedestrian": "unknown",
    "driver": "unknown", "child": "unknown", "kid": "unknown", "group": "unknown",
    "guard": "guard", "guards": "guard",
    "worker": "staff", "workers": "staff", "employee": "staff", "employees": "staff", "staff": "staff",
    "technician": "staff", "mechanic": "staff", "loader": "staff", "loaders": "staff",
    "courier": "delivery",
    "visitor": "visitor", "visitors": "visitor", "customer": "visitor",
    "intruder": "suspect", "intruders": "suspect", "trespasser": "suspect", "trespassers": "suspect",
    "suspect": "suspect", "burglar": "suspect", "thief": "suspect", "stranger": "suspect",
    "firefighter": "emergency", "firefighters": "emergency", "paramedic": "emergency",
    "paramedics": "emergency", "policeman": "emergency", "police": "emergency",
}
PERSON_PLURAL = {"people", "persons", "individuals", "men", "women", "guards", "workers", "employees",
                 "loaders", "visitors", "intruders", "trespassers", "firefighters", "paramedics",
                 "group"}
PERSON_LABELS = {"guard": "Security guard", "staff": "Worker", "delivery": "Delivery person",
                 "visitor": "Visitor", "emergency": "Emergency responder", "unknown": "Person"}
PERSON_LABEL_OVERRIDE = {"intruder": "Intruder", "intruders": "Intruders", "trespasser": "Trespasser",
                         "trespassers": "Trespassers", "suspect": "Suspect", "burglar": "Burglar",
                         "thief": "Suspected thief", "stranger": "Unidentified person",
                         "driver": "Driver", "child": "Child", "kid": "Child"}
GARMENTS = {"hoodie", "jacket", "vest", "uniform", "coat", "shirt", "cap", "helmet", "raincoat",
            "sweatshirt", "jersey", "hat"}

ANIMALS = {"dog": "dog", "dogs": "dog", "cat": "cat", "cats": "cat", "cow": "cow", "cows": "cow",
           "cattle": "cow", "monkey": "monkey", "monkeys": "monkey", "deer": "deer", "fox": "fox",
           "snake": "snake", "bird": "bird", "birds": "bird", "boar": "boar", "goat": "goat",
           "goats": "goat", "pig": "pig"}
ANIMAL_PLURAL = {"dogs", "cats", "cows", "cattle", "monkeys", "birds", "goats"}

NUM_WORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
             "seven": 7, "eight": 8, "nine": 9, "ten": 10}

# --- hazards / objects (regex on a lower-cased clause) ------------------------
HAZARD_PATTERNS = [
    ("fire", "Fire", r"\b(?:flames?|blaze|burning|on fire|fire)\b(?!\s+(?:truck|engine|extinguisher|exit|alarm|station|brigade|department|dept|fighters?|crew))"),
    ("smoke", "Smoke", r"\bsmoke\b(?!\s+detector)|\bsmou?ldering\b"),
    ("weapon", "Weapon", r"\b(?:gun|weapon|firearm|knife|machete|armed)\b"),
    ("fence_damage", "Damaged fence", r"\b(?:hole|gap|cut|breach|damage)\w*\s+(?:in|of|to)\s+(?:the\s+)?fence|\bfence\s+(?:is\s+|has been\s+)?(?:cut|damaged|broken|breached)"),
    ("forced_entry", "Forced entry", r"\b(?:gate|door|lock)\s+(?:has been\s+|was\s+)?(?:forced|broken|smashed)|\bforced\s+(?:open|entry)|\bbroken\s+(?:window|lock|glass)|\bwindow\s+(?:broken|smashed)"),
    ("open_entry", "Open entry point", r"\b(?:garage door|roller door|shutter|dock door|gate|door)s?\s+(?:is\s+|left\s+|remains?\s+|found\s+)?(?:wide\s+)?(?:open|ajar|unlocked)\b|\bopen\s+(?:garage door|roller door|dock door)"),
    ("collision", "Collision", r"\b(?:collision|crash(?:ed)?|accident|collided)\b"),
    ("spill", "Spill or leak", r"\b(?:oil|chemical|fuel|water)?\s*spill\b|\bleak(?:ing|age|s)?\b|\bflood(?:ing|ed)?\b"),
]
UNATTENDED_RE = re.compile(
    r"\b(?:(?:unattended|abandoned|left[- ]behind|suspicious|unclaimed)\s+(?:(?:[a-z]+)\s+){0,2}?"
    r"(?P<obj1>bag|backpack|package|parcel|box|luggage|suitcase|object|item|briefcase)s?"
    r"|(?P<obj2>bag|backpack|package|parcel|box|luggage|suitcase|briefcase)\s+(?:was\s+|is\s+)?(?:left\s+)?(?:unattended|abandoned|behind))\b")
TOOL_RE = re.compile(r"\b(ladder|crowbar|bolt cutters?|wire cutters?|sledgehammer|rope)\b")

# --- activities --------------------------------------------------------------
ACTIVITY_PATTERNS = [
    ("tampering", r"\b(?:tamper\w*|forc(?:es|ing|ed)\s+(?:the\s+)?(?:gate|door|lock)|pr(?:ies|ying|ises)\b|pick(?:s|ing)\s+(?:the\s+)?lock|(?:tries|trying|attempts?|attempting)\s+(?:to\s+)?(?:open|unlock|enter|force|break)|(?:tries|trying|tried|attempts?|attempting)\s+(?:the\s+)?(?:gate|door|handle|lock|window)s?|checks?\s+(?:the\s+)?(?:gate|door|handles?|lock)s?|checking\s+(?:the\s+)?(?:gate|doors?|door handles|handles?|lock)s?|cutting\s+(?:the\s+)?(?:fence|lock|chain)|breaking\s+in|shak(?:es|ing)\s+(?:the\s+)?(?:gate|fence|door))"),
    ("climbing", r"\b(?:climb\w*|scal(?:es|ing|ed)|jump(?:s|ing|ed)\s+(?:over|the)|hopp(?:es|ing|ed)\s+(?:over|the)|vault\w*)\b"),
    ("down", r"\b(?:lying|laying|lies|collaps\w+|unconscious|motionless|injured|fallen|fainted|faints)\b"),
    ("running", r"\b(?:runs?|running|sprint\w*|fleeing|flees|bolts)\b"),
    ("loitering", r"\b(?:loiter\w*|linger\w*|lurk\w*|hang(?:s|ing)\s+around|pac(?:es|ing)\s+(?:back|around|near)|casing|skulk\w*)\b"),
    ("photographing", r"\b(?:filming|photograph\w*|taking\s+(?:photos|pictures|photographs))\b"),
    ("entering", r"\b(?:enters?|entering|entered|arriv(?:es|ing|ed)|pull(?:s|ing)\s+in(?:to)?|drives?\s+in(?:to)?|driving\s+in|comes?\s+in|coming\s+in|turns?\s+into|reverses?\s+into|passes?\s+through|drives?\s+through)\b"),
    ("exiting", r"\b(?:exits?|exiting|exited|leav(?:es|ing)|departs?|departing|drives?\s+(?:out|off|away)|driving\s+(?:out|off|away)|pull(?:s|ing)\s+out|heads?\s+out)\b"),
    ("loading", r"\b(?:load(?:s|ing|ed)|unload(?:s|ing|ed))\b"),
    ("parked", r"\b(?:park(?:s|ed|ing)|stationary|idl(?:es|ing)|stopped)\b"),
    ("standing", r"\b(?:stand(?:s|ing)|waiting|waits|sit(?:s|ting))\b"),
    ("walking", r"\b(?:walk(?:s|ing)|stroll\w*|crossing|crosses|approach(?:es|ing)|heads?\s+(?:to|toward|towards)|moving|moves)\b"),
    ("driving", r"\b(?:driv(?:es|ing)|drove|passes|passing)\b"),
    ("patrolling", r"\b(?:patrol\w*|inspect\w*)\b"),
    ("carrying", r"\b(?:carry(?:ing|ies)|holding|holds|hauling)\b"),
]
ACTIVITY_PRIORITY = ["tampering", "climbing", "down", "running", "loitering", "photographing",
                     "entering", "exiting", "loading", "parked", "standing", "walking", "driving",
                     "carrying", "patrolling"]
_ACT_RE = [(a, re.compile(p)) for a, p in ACTIVITY_PATTERNS]


def find_activities(clause: str) -> list:
    return [a for a, rx in _ACT_RE if rx.search(clause)]


def primary_activity(acts):
    for a in ACTIVITY_PRIORITY:
        if a in acts:
            return a
    return None


# --- zones --------------------------------------------------------------------
_ZONE_ALIASES = sorted(((a, z.id) for z in config.ZONES for a in z.aliases),
                       key=lambda t: -len(t[0]))
_ZONE_RE = [(re.compile(r"\b" + re.escape(a) + r"\b"), zid) for a, zid in _ZONE_ALIASES]
_GOOD_PREP = {"at", "near", "by", "in", "outside", "inside", "around", "through", "into", "via", "to",
              "toward", "towards", "on", "beside", "behind", "along", "over", "across", "of", "from_"}


def find_zones(text: str):
    """[(start, zone_id)] for every zone mention (longest alias wins)."""
    low = text.lower()
    masked = low
    found = []
    for rx, zid in _ZONE_RE:
        for m in rx.finditer(masked):
            found.append((m.start(), zid))
            masked = masked[:m.start()] + " " * (m.end() - m.start()) + masked[m.end():]
    return sorted(found)


def pick_zone(text: str):
    """Zone a clause is 'about': first mention not introduced by 'from'."""
    low = text.lower()
    found = find_zones(low)
    if not found:
        return None
    for start, zid in found:
        prev = re.findall(r"[a-z]+", low[:start])[-1:]
        if prev and prev[0] == "from":
            continue
        return zid
    return found[0][1]


def mask_zones(low: str) -> str:
    """Blank out zone names so 'loading dock' / 'parking lot' don't read as activities."""
    out = low
    for rx, _ in _ZONE_RE:
        out = rx.sub(lambda m: " " * len(m.group(0)), out)
    return out


def zone_from_location(loc: str):
    """Telemetry 'location' strings such as 'gate' or 'main gate'."""
    z = find_zones(str(loc))
    return z[0][1] if z else None


# --- plates ----------------------------------------------------------------------
PLATE_RE = re.compile(r"(?:plate|registration|reg\.?)\s*(?:number|no\.?|#|:)?\s*([A-Z0-9][A-Z0-9-]{3,11})\b", re.I)


def find_plate(text: str):
    for m in PLATE_RE.finditer(text):
        cand = m.group(1).replace("-", "").upper()
        if any(c.isdigit() for c in cand):
            return cand
    return None


# --- query-side ontology ---------------------------------------------------------------
@dataclass
class ObjectFilter:
    kinds: set = field(default_factory=set)
    types: set = field(default_factory=set)
    roles: set = field(default_factory=set)
    colors: set = field(default_factory=set)
    substrings: set = field(default_factory=set)   # make / model / plate / free word
    raw: str = ""

    def empty(self):
        return not (self.kinds or self.types or self.roles or self.colors or self.substrings)


_STOP = {"the", "a", "an", "all", "any", "show", "me", "events", "event", "of", "for", "and", "or", "that",
         "in", "at", "on", "video", "frames", "frame", "were", "was", "there", "to", "by", "with", "list",
         "find", "get", "what", "which", "how", "many", "times", "did", "do", "does", "when", "today",
         "have", "has", "been", "seen", "spotted", "sightings", "sighting", "activity", "were", "is",
         "are", "enter", "entered", "enters", "visit", "visited", "this", "day", "please", "tell", "us",
         "objects", "object", "my", "our", "near", "main", "gate", "garage", "parking", "lot", "loading",
         "dock", "building", "yard", "fence", "storage", "rear", "between", "after", "before", "from",
         "until", "around", "morning", "afternoon", "evening", "night", "midnight", "noon", "overnight"}


def parse_object_phrase(text: str) -> ObjectFilter:
    """Turn free text ('blue ford f150', 'all trucks', 'people') into a structured filter."""
    f = ObjectFilter(raw=text)
    for tok in re.findall(r"[a-z0-9]+(?:-[a-z0-9]+)*", text.lower()):
        if tok in _STOP or re.fullmatch(r"\d{1,2}", tok) or re.fullmatch(r"\d{1,2}(?:am|pm)", tok):
            continue
        if tok in COLORS:
            f.colors.add("grey" if tok == "gray" else tok)
        elif tok in VEHICLE_NOUNS:
            t = VEHICLE_NOUNS[tok]
            if t == "vehicle":
                f.kinds.add("vehicle")
            else:
                f.types.add(t)
        elif tok in MODEL_TYPES:
            f.types.add(MODEL_TYPES[tok])
            f.substrings.add(tok.replace("-", ""))
        elif tok in PERSON_NOUNS:
            role = PERSON_NOUNS[tok]
            if role == "unknown":
                f.kinds.add("person")
            else:
                f.roles.add(role)
                f.kinds.add("person")
        elif tok in ANIMALS:
            f.types.add(ANIMALS[tok])
        elif tok in ("animal", "animals", "wildlife", "pet", "pets"):
            f.kinds.add("animal")
        elif tok in ("hazard", "hazards", "danger", "emergency", "emergencies"):
            f.kinds.add("hazard")
        elif tok in ("fire", "flames", "flame"):
            f.types.add("fire")
        elif tok in ("smoke",):
            f.types.add("smoke")
        elif tok in ("backpack", "bag", "package", "parcel", "luggage", "unattended", "abandoned"):
            f.types.add("unattended_object")
        elif tok in GARMENTS or tok in ("ladder", "crowbar", "rope", "sledgehammer", "hood", "hooded"):
            f.substrings.add("hoodie" if tok in ("hood", "hooded") else tok)
        elif tok in MAKES:
            f.substrings.add(tok)
        elif re.fullmatch(r"[a-z]*\d[a-z0-9]*", tok) and len(tok) >= 4:
            f.substrings.add(tok)  # plate or model
        elif tok in ("suspect", "suspects", "intruders"):
            f.roles.add("suspect")
    return f
