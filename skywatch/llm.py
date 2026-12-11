"""Optional LLM layer.

The agent is fully functional without it (rules + SQLite index). When
ANTHROPIC_API_KEY is set, the LLM is used for two jobs only:
  * polishing the one-sentence video summary, and
  * answering questions the structured router could not (retrieval-augmented:
    it sees only the retrieved log / alert lines, never raw guesses).
Every call is time-boxed and any failure silently falls back to the rules path.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

API_URL = "https://api.anthropic.com/v1/messages"


class LLM:
    def __init__(self):
        self.key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        self.model = os.environ.get("SKYWATCH_LLM_MODEL", "claude-haiku-5-5")
        self.timeout = float(os.environ.get("SKYWATCH_LLM_TIMEOUT", "12"))

    @property
    def available(self) -> bool:
        return bool(self.key)

    def complete(self, system: str, user: str, max_tokens: int = 300):
        if not self.available:
            return None
        body = json.dumps({"model": self.model, "max_tokens": max_tokens, "system": system,
                           "messages": [{"role": "user", "content": user}]}).encode()
        req = urllib.request.Request(API_URL, data=body, method="POST", headers={
            "content-type": "application/json", "x-api-key": self.key, "anthropic-version": "2023-06-01"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.load(r)
            return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip() or None
        except Exception:
            return None

    # -- the two jobs ------------------------------------------------------------
    def polish_summary(self, facts: str, draft: str):
        return self.complete(
            "You write one-sentence summaries of a drone security patrol for a property owner. "
            "Use only the facts given. Exactly one sentence, under 45 words, plain language, no markdown.",
            f"Facts:\n{facts}\n\nDraft summary:\n{draft}\n\nRewrite as one sentence.", 120)

    def answer(self, question: str, context: str):
        return self.complete(
            "You are the analyst for a drone security system. Answer the question using ONLY the log and alert "
            "lines provided. Quote times as HH:MM. If the lines do not contain the answer, say so. "
            "Be concise (max 4 sentences), no markdown.",
            f"Question: {question}\n\nLogs and alerts:\n{context}", 260)


# ------------------------------------------------------------------------------------------------
# Vision: describe one video frame. This is what turns real video into the text the pipeline reads.
# ------------------------------------------------------------------------------------------------
import base64
import re

OPENAI_URL = "https://api.openai.com/v1/chat/completions"
_DATA_URL = re.compile(r"^data:(image/(?:jpeg|png|webp));base64,([A-Za-z0-9+/=\s]+)$")
MAX_IMAGE_BYTES = 1_200_000

VISION_PROMPT = (
    "You are the camera analyst for a property security drone. Describe only what is clearly visible in this one frame "
    "in one or two short plain sentences. Name each vehicle with its colour and type (car, truck, van, motorcycle, bus, "
    "forklift, ambulance), and a plate number only if it is readable. Name each person by clothing and what they are doing "
    "(walking, standing, loitering, running, loading boxes, climbing, carrying a bag). Mention animals, an unattended bag or "
    "box, open doors or gates, smoke, fire and damage if you see them. If you can tell where it is, use one of: main gate, "
    "parking lot, garage, main building, loading dock, storage yard, rear fence. Never identify anyone by name or face, "
    "and do not guess what you cannot see. If there are no people, vehicles, animals or hazards, answer exactly: "
    "No activity detected."
)


class VisionError(Exception):
    """Raised with a short message that is safe to show to the user (never contains a key)."""

    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def parse_data_url(url: str):
    """Validate a base64 image data URL; returns (mime, bytes). Raises VisionError(422) when it is not an image."""
    m = _DATA_URL.match(url or "")
    if not m:
        raise VisionError("Frame must be a JPEG, PNG or WebP data URL.", 422)
    try:
        raw = base64.b64decode(re.sub(r"\s", "", m.group(2)), validate=True)
    except Exception:
        raise VisionError("Frame image is not valid base64.", 422)
    if len(raw) > MAX_IMAGE_BYTES:
        raise VisionError("Frame image is too large; the browser should shrink it first.", 413)
    ok = raw[:3] == b"\xff\xd8\xff" or raw[:8] == b"\x89PNG\r\n\x1a\n" or (raw[:4] == b"RIFF" and raw[8:12] == b"WEBP")
    if not ok:
        raise VisionError("Frame image does not look like a real image.", 422)
    return m.group(1), raw


def clean_caption(text: str) -> str:
    text = re.sub(r"[`*_#>]+", "", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:560]


class Vision:
    """Pluggable frame captioner. OpenAI first (OPENAI_API_KEY), Anthropic as a fallback (ANTHROPIC_API_KEY)."""

    def __init__(self):
        self.openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
        self.anthropic_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        self.provider = "openai" if self.openai_key else ("anthropic" if self.anthropic_key else None)
        default = "gpt-4o-mini" if self.provider == "openai" else "claude-haiku-5-5"
        self.model = os.environ.get("SKYWATCH_VISION_MODEL", default)
        self.detail = os.environ.get("SKYWATCH_VISION_DETAIL", "auto")
        self.timeout = float(os.environ.get("SKYWATCH_VISION_TIMEOUT", "40"))

    @property
    def available(self) -> bool:
        return self.provider is not None

    def caption(self, data_url: str) -> str:
        mime, raw = parse_data_url(data_url)
        if not self.available:
            raise VisionError("Video analysis is not set up on this server. Add OPENAI_API_KEY as an environment variable.", 503)
        if self.provider == "openai":
            body = {"model": self.model, "max_completion_tokens": 300,
                    "messages": [{"role": "system", "content": VISION_PROMPT},
                                 {"role": "user", "content": [{"type": "text", "text": "Describe this frame."},
                                                              {"type": "image_url", "image_url": {"url": data_url, "detail": self.detail}}]}]}
            req = urllib.request.Request(OPENAI_URL, data=json.dumps(body).encode(), method="POST",
                                         headers={"content-type": "application/json", "authorization": f"Bearer {self.openai_key}"})
        else:
            body = {"model": self.model, "max_tokens": 300, "system": VISION_PROMPT,
                    "messages": [{"role": "user", "content": [
                        {"type": "image", "source": {"type": "base64", "media_type": mime, "data": base64.b64encode(raw).decode()}},
                        {"type": "text", "text": "Describe this frame."}]}]}
            req = urllib.request.Request(API_URL, data=json.dumps(body).encode(), method="POST", headers={
                "content-type": "application/json", "x-api-key": self.anthropic_key, "anthropic-version": "2023-06-01"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                data = json.load(r)
        except urllib.error.HTTPError as e:
            hint = {401: "The API key was rejected. Check the key on the server.", 403: "The API key is not allowed to use this model.",
                    404: "That model is not available. Set SKYWATCH_VISION_MODEL to one your account can use.",
                    429: "The vision API is rate limiting or out of quota."}.get(e.code, f"The vision API returned an error ({e.code}).")
            raise VisionError(hint, 502)
        except Exception:
            raise VisionError("Could not reach the vision API. Try again in a moment.", 502)
        if self.provider == "openai":
            text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        else:
            text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        text = clean_caption(text)
        if not text:
            raise VisionError("The vision model returned an empty description.", 502)
        return text
