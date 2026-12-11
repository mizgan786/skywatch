"""FastAPI app: serves the video analyzer page and three small JSON endpoints.

There is deliberately no video upload endpoint. The browser decodes the video and sends one
small JPEG per sampled frame, so a video of any length or size works and nothing big ever hits
the server. The server holds no per-user state: summary and question endpoints are sent the
frame descriptions they need.
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import video
from .llm import LLM, LLMError

STATIC = Path(__file__).resolve().parent.parent / "static"

MAX_BODY_FRAME = 3 * 1024 * 1024      # one JPEG frame (the browser sends ~50-150 KB)
MAX_BODY_TEXT = 12 * 1024 * 1024      # frame descriptions for a very long video
RATE_FRAMES_PER_MIN = 300             # per client
RATE_TEXT_PER_MIN = 60

app = FastAPI(title="SkyWatch - video analyzer", version="3.0")
app.add_middleware(GZipMiddleware, minimum_size=1024)
llm = LLM()


# ------------------------------------------------------------------------------ models
class FrameReq(BaseModel):
    image: str = Field(..., max_length=2_800_000)
    t: float = Field(0, ge=0, le=10 * 24 * 3600)
    context: str = Field("", max_length=600)
    prev: str = Field("", max_length=500)


class FrameIn(BaseModel):
    t: float = Field(..., ge=0)
    d: str = Field("", max_length=400)
    c: str = Field("none", max_length=10)
    r: str = Field("", max_length=300)


class SummaryReq(BaseModel):
    frames: list[FrameIn] = Field(..., max_length=100_000)
    duration: float = Field(0, ge=0)
    context: str = Field("", max_length=600)


class AskReq(BaseModel):
    question: str = Field(..., min_length=1, max_length=400)
    frames: list[FrameIn] = Field(..., max_length=100_000)
    context: str = Field("", max_length=600)


# ------------------------------------------------------------------------------ API
@app.get("/api/health")
def health():
    return {"ok": True, "version": app.version}


@app.get("/api/config")
def config():
    return {"llm": llm.available, "model": llm.model, "provider": llm.provider}


def _call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except LLMError as e:
        raise HTTPException(e.status, e.message)
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.post("/api/video/frame")
def analyze_frame(req: FrameReq):
    return _call(video.analyze_frame, llm, req.image, req.t, req.context, req.prev)


@app.post("/api/video/summary")
def summary(req: SummaryReq):
    frames = [f.model_dump() for f in req.frames]
    return {"summary": _call(video.summarize, llm, frames, req.duration, req.context)}


@app.post("/api/video/ask")
def ask(req: AskReq):
    frames = [f.model_dump() for f in req.frames]
    return {"answer": _call(video.answer, llm, req.question, frames, req.context)}


# ------------------------------------------------------------------------------ middleware
_HITS: dict = defaultdict(deque)
_HLOCK = threading.Lock()


def _allow(key: str, per_min: int) -> bool:
    now = time.time()
    with _HLOCK:
        q = _HITS[key]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= per_min:
            return False
        q.append(now)
        if len(_HITS) > 5000:
            for k in [k for k, v in _HITS.items() if not v or now - v[-1] > 60]:
                _HITS.pop(k, None)
        return True


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": ("default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                                "font-src 'self' https://fonts.gstatic.com; "
                                "img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; "
                                "frame-ancestors 'self' https://*.hf.space"),
}


@app.middleware("http")
async def guard(request: Request, call_next):
    path = request.url.path
    if request.method == "POST" and path.startswith("/api/"):
        limit = MAX_BODY_FRAME if path == "/api/video/frame" else MAX_BODY_TEXT
        try:
            size = int(request.headers.get("content-length", "0") or 0)
        except ValueError:
            size = 0
        if size > limit:
            return JSONResponse({"detail": "Request too large."}, status_code=413)
        ip = (request.headers.get("x-forwarded-for", "").split(",")[0].strip()
              or (request.client.host if request.client else "?"))
        per_min = RATE_FRAMES_PER_MIN if path == "/api/video/frame" else RATE_TEXT_PER_MIN
        if not _allow(f"{ip}|{path}", per_min):
            return JSONResponse({"detail": "Too many requests. Slow down a little."}, status_code=429,
                                headers={"Retry-After": "10"})
    resp = await call_next(request)
    for k, v in SECURITY_HEADERS.items():
        resp.headers.setdefault(k, v)
    return resp


# ------------------------------------------------------------------------------ static
if STATIC.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})
