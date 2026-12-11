"""Video analysis prompts and parsing.

The browser cuts the video into frames (so any length works and nothing large is uploaded);
each frame comes here, is described by a vision model, and the description is validated into a
fixed structure the dashboard can rely on.
"""
from __future__ import annotations

import base64
import binascii
import json
import re

from .llm import LLM, LLMError

CONCERNS = ("none", "low", "medium", "high", "critical")
KINDS = ("person", "vehicle", "animal", "object", "hazard")
MAX_IMAGE_BYTES = 2_000_000

FRAME_SYSTEM = (
    "You are the analyst for a security camera or drone. You are shown ONE frame from a video and must "
    "describe it for a security log.\n"
    "Reply with a single JSON object and nothing else (no markdown), with exactly these keys:\n"
    '  "description": one or two plain sentences on what is visible,\n'
    '  "subjects": a list (max 12) of {"kind": "person|vehicle|animal|object|hazard", '
    '"label": short consistent label such as "person in dark hoodie" or "white van", '
    '"activity": what it is doing, or ""},\n'
    '  "concern": one of "none","low","medium","high","critical",\n'
    '  "concern_reason": why, in one sentence, or "" when concern is none,\n'
    '  "recommended_action": one short sentence, or "".\n'
    "Concern scale: none = routine; low = worth a note; medium = unusual or possibly unsafe and worth a "
    "look; high = likely intrusion, injury or danger; critical = emergency in progress (fire, violence, "
    "break-in, someone down). Be calibrated: do not flag ordinary activity, and do not miss real danger. "
    "Describe only what you can see. Never name or guess who a person is. If the frame is dark, blurry "
    "or empty, say so and use concern none.\n"
    "If a previous frame summary is given, reuse the same labels for the same subjects so they can be "
    "followed through the video."
)

SUMMARY_SYSTEM = (
    "You write the report for a security video. You get timestamped frame descriptions, each with a "
    "concern level. Use only what they say.\n"
    "Format (plain text, no markdown symbols):\n"
    "First, 2 to 5 sentences saying what the video shows overall and whether anything needs attention.\n"
    "Then a line 'Key moments:' followed by up to 8 lines, each starting '- ' then the timestamp (m:ss "
    "or h:mm:ss) and what happened. If nothing notable happened, write '- Nothing notable.'"
)

ASK_SYSTEM = (
    "You answer questions about a video using ONLY the timestamped frame descriptions provided. "
    "Quote times as m:ss (or h:mm:ss for videos over an hour). Frames are samples, so say 'around' "
    "when the exact moment is uncertain. If the descriptions do not contain the answer, say so. "
    "Be concise (max 5 sentences), plain text, no markdown."
)


def fmt_t(seconds: float) -> str:
    s = max(0, int(round(seconds)))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


# ------------------------------------------------------------------------------ frame analysis
def decode_image(data_url: str) -> bytes:
    """Accepts a data: URL or bare base64 of a JPEG/PNG/WebP. Returns raw bytes or raises ValueError."""
    if not isinstance(data_url, str) or not data_url:
        raise ValueError("no image")
    b64 = data_url.split(",", 1)[1] if data_url.startswith("data:") else data_url
    try:
        raw = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("image is not valid base64")
    if len(raw) > MAX_IMAGE_BYTES:
        raise ValueError("image too large (frames are resized in the browser; this one was not)")
    if raw[:3] == b"\xff\xd8\xff":
        return raw
    if raw[:8] == b"\x89PNG\r\n\x1a\n" or raw[:4] == b"RIFF":
        return raw
    raise ValueError("unsupported image type")


def _media_type(raw: bytes) -> str:
    if raw[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if raw[:4] == b"RIFF":
        return "image/webp"
    return "image/png"


def _clip(s, n):
    return s.strip()[:n] if isinstance(s, str) else ""


def parse_frame_json(text: str) -> dict:
    """Pull the JSON object out of a model reply and coerce it to the fixed structure."""
    t = (text or "").strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t, flags=re.I)
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON in model reply")
    obj = json.loads(t[start:end + 1])
    if not isinstance(obj, dict):
        raise ValueError("reply was not an object")
    concern = str(obj.get("concern", "none")).strip().lower()
    if concern not in CONCERNS:
        concern = "none"
    subjects = []
    for s in (obj.get("subjects") or [])[:12]:
        if not isinstance(s, dict):
            continue
        kind = str(s.get("kind", "object")).strip().lower()
        label = _clip(s.get("label"), 60)
        if not label:
            continue
        subjects.append({"kind": kind if kind in KINDS else "object", "label": label,
                         "activity": _clip(s.get("activity"), 120)})
    reason = _clip(obj.get("concern_reason"), 240)
    return {"description": _clip(obj.get("description"), 400) or "No description.",
            "subjects": subjects, "concern": concern,
            "concern_reason": reason if concern != "none" else "",
            "recommended_action": _clip(obj.get("recommended_action"), 200) if concern != "none" else ""}


def analyze_frame(llm: LLM, image_data_url: str, t: float, context: str = "", prev: str = "") -> dict:
    raw = decode_image(image_data_url)
    note = f"Frame at {fmt_t(t)} into the video."
    if context.strip():
        note += f"\nContext from the operator: {context.strip()[:500]}"
    if prev.strip():
        note += f"\nPrevious frame summary (reuse its labels): {prev.strip()[:400]}"
    content = [
        {"type": "image", "source": {"type": "base64", "media_type": _media_type(raw),
                                       "data": base64.b64encode(raw).decode()}},
        {"type": "text", "text": note},
    ]
    last_err = None
    for _ in range(2):  # one retry if the model wraps or garbles the JSON
        text = llm.complete(FRAME_SYSTEM, content, max_tokens=600)
        try:
            return parse_frame_json(text)
        except (ValueError, json.JSONDecodeError) as e:
            last_err = e
    raise LLMError(f"The model did not return a usable description ({last_err}).", 502)


# ------------------------------------------------------------------------------ text over many frames
def frame_lines(frames: list[dict]) -> list[str]:
    lines = []
    for f in frames:
        try:
            t = float(f.get("t", 0))
        except (TypeError, ValueError):
            continue
        c = f.get("c", "none")
        tag = "" if c in ("none", None, "") else f" [{c}]"
        why = f" ({f['r']})" if f.get("r") else ""
        lines.append(f"{fmt_t(t)}{tag} {_clip(f.get('d'), 300)}{why}")
    return lines


def _chunk(lines: list[str], limit: int) -> list[list[str]]:
    chunks, cur, size = [], [], 0
    for ln in lines:
        if cur and size + len(ln) + 1 > limit:
            chunks.append(cur)
            cur, size = [], 0
        cur.append(ln)
        size += len(ln) + 1
    if cur:
        chunks.append(cur)
    return chunks


def summarize(llm: LLM, frames: list[dict], duration: float = 0, context: str = "",
              budget: int = 60_000) -> str:
    """One call for normal videos; for very long ones, summarise chunks then summarise the summaries."""
    lines = frame_lines(frames)
    if not lines:
        return "No frames were analysed."
    head = f"Video length: {fmt_t(duration)}.\n" if duration else ""
    if context.strip():
        head += f"Operator context: {context.strip()[:500]}\n"
    level = 0
    while sum(len(x) + 1 for x in lines) > budget and level < 4:
        parts = []
        for ch in _chunk(lines, budget // 2):
            body = "\n".join(ch)
            parts.append(llm.complete(
                "Condense these timestamped security-video frame descriptions into at most 12 lines. "
                "Keep every timestamp that matters, every concern level above none, and every subject "
                "that appears or leaves. Plain text.", body, max_tokens=700))
        lines = [p.replace("\n", " | ") for p in parts]
        level += 1
    return llm.complete(SUMMARY_SYSTEM, head + "\n".join(lines), max_tokens=700)


def select_for_question(frames: list[dict], question: str, budget: int = 60_000) -> list[str]:
    lines = frame_lines(frames)
    if sum(len(x) + 1 for x in lines) <= budget:
        return lines
    words = {w for w in re.findall(r"[a-z0-9]{3,}", question.lower())}
    scored = []
    for i, (f, ln) in enumerate(zip(frames, lines)):
        score = len(words & set(re.findall(r"[a-z0-9]{3,}", ln.lower())))
        if f.get("c") in ("medium", "high", "critical"):
            score += 2
        scored.append((score, i))
    keep, size = set(), 0
    for score, i in sorted(scored, key=lambda x: (-x[0], x[1])):
        if size + len(lines[i]) + 1 > budget:
            break
        keep.add(i)
        size += len(lines[i]) + 1
    return [lines[i] for i in sorted(keep)]


def answer(llm: LLM, question: str, frames: list[dict], context: str = "") -> str:
    lines = select_for_question(frames, question)
    if not lines:
        return "There are no analysed frames to answer from yet."
    head = f"Operator context: {context.strip()[:500]}\n" if context.strip() else ""
    return llm.complete(ASK_SYSTEM, f"{head}Question: {question}\n\nFrame descriptions:\n" + "\n".join(lines),
                        max_tokens=400)
