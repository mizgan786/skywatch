---
title: SkyWatch
sdk: docker
app_port: 7860
---

# SkyWatch: security video analyzer

Open the page, drop in a video, and SkyWatch watches it for you: it logs the people, vehicles and objects it sees, raises alerts for anything unusual or dangerous, writes a summary, and answers questions about the footage ("when did the person in the hoodie appear?").

**There is no length or size limit.** A 54-second clip and a 3-hour recording use the same code path.

## The console

A sidebar switches between pages (or press 1 to 9 and 0):

| Page | What it does |
|---|---|
| Overview | Threat headline, concern timeline, key numbers, what needs attention |
| Video Analysis | Load a video (or drop one anywhere), watch it, follow the live analysis |
| Event Logs | Alerts, rule hits, first sightings and failed frames in video order, plus a session log |
| Security Alerts | Alerts by level with thumbnails; mark reviewed, jump to the frame |
| Frame Explorer | Every analyzed frame as a card, filterable by concern |
| Subjects | People, vehicles and objects with first and last seen |
| Agent Chat | Ask questions about the footage; timestamps in answers are clickable |
| Zones & Rules | Name areas of interest (sent to the analyst) and add your own alert rules (client side word matching) |
| Reports | Download Markdown, CSV or JSON, or copy the summary |
| Settings | Default frame gap, parallel calls, default footage description, dark or light theme |

Zones, rules and settings are saved in the browser (localStorage). Fonts load from Google Fonts, which the server's Content-Security-Policy allows; the page falls back to system fonts offline.

## How it works

```
your video ──(stays in your browser)──> frame sampler ──> one small JPEG per sampled frame
                                                              │
                                  /api/video/frame  ──> vision model ──> description, subjects, concern level
                                                              │
        browser: alerts (consecutive concerning frames), subjects, timeline, frame log
                                                              │
                     /api/video/summary and /api/video/ask  (text only; long videos are summarised in chunks)
```

* The browser decodes the video and picks a frame every N seconds (you choose; the default adapts to the length). Only 768 px JPEGs, around 50 to 150 KB each, are sent. The video itself is never uploaded, which is why file size and length do not matter.
* Each frame is described by a vision model as structured JSON: description, subjects (person / vehicle / animal / object / hazard), concern level (none, low, medium, high, critical) and a reason.
* Alerts are runs of consecutive frames rated medium or worse. Severity is the worst frame in the run.
* The summary and questions use only the frame descriptions. Very long videos are condensed in chunks first, and questions pick the most relevant frames, so nothing is cut off.
* Failed frames (network blip, model error) are retried automatically; any still failing are listed and can be retried with one click. Stopping early keeps everything analysed so far.

## Run it

You need an API key for a vision-capable model: **OpenAI** or **Anthropic**. Whichever key you set is used (if both are set, Anthropic wins unless you set `SKYWATCH_PROVIDER=openai`).

```bash
pip install -r requirements.txt
export OPENAI_API_KEY=sk-...                 # or: export ANTHROPIC_API_KEY=sk-ant-...
export SKYWATCH_LLM_MODEL=gpt-4o-mini        # optional; any vision-capable model your key can use
export SKYWATCH_PROVIDER=openai              # optional; only needed if both keys are set
uvicorn skywatch.server:app --port 8000      # open http://localhost:8000
```

Cost is one model call per sampled frame, so a shorter sampling gap on a long video costs more. The page shows the frame count before you start.

## Deploy

* **Render**: push this folder to GitHub, create a *Blueprint* from `render.yaml`, and set `OPENAI_API_KEY` (or `ANTHROPIC_API_KEY`).
* **Hugging Face Spaces**: create a *Docker* Space, push this folder, add `OPENAI_API_KEY` as a secret.
* Any container host: `docker build -t skywatch . && docker run -p 8000:7860 -e OPENAI_API_KEY=... skywatch`.

If the page is public, anyone can spend your key. The server rate-limits each client (300 frames per minute), but put it behind a login if you share the link widely.

## Honest limits

* Frames are samples. Anything shorter than the sampling gap can be missed, so use a smaller gap for fast events.
* Identity is by appearance label only ("person in dark hoodie"). Two similar people can merge, and one person described differently can split. There is no face recognition.
* Alert levels are the vision model's judgement, so treat them as leads to check.
* The browser must be able to play the file. Some `.mkv`, `.avi` and HEVC files cannot be decoded by browsers; convert those to MP4 (H.264) or WebM.

## Files

| File | Job |
|---|---|
| `skywatch/server.py` | FastAPI app, size and rate limits, three endpoints |
| `skywatch/video.py` | Prompts, frame JSON validation, chunked summaries, question retrieval |
| `skywatch/llm.py` | OpenAI / Anthropic client with retries and readable errors |
| `static/app.js` | Frame sampling, parallel analysis, retries, the sidebar pages |
| `static/aggregate.js` | Alerts, subjects, timeline buckets, rules and the event log (pure functions) |

## Tests

```bash
pip install -r requirements-dev.txt && pytest      # API, parsing, long-video handling, limits (a fake model server is used)
node tests/aggregate.test.js                       # alert / subject / timeline logic
npm i jsdom && node tests/page.test.js             # renders every page with synthetic results
```
