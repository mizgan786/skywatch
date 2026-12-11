---
title: SkyWatch
sdk: docker
app_port: 7860
---

# SkyWatch: drone security analyst agent

A docked drone patrols a property every day. SkyWatch ingests its **telemetry** (position, altitude, battery, GPS, link, wind) and **video frames**, understands both as they arrive, keeps a memory of every object it has seen, **logs** activity, **raises alerts** the moment something needs attention, and answers questions about the day.

```
telemetry ─┐
           ├─> detector ──> tracker (identity, entries/exits, dwell) ──> rule engine ──> alerts ─┐
frame text ┘                         │                                                           ├─> SQLite index (+FTS5) ──> agent Q&A, summary, dashboard
                                     └──────────────────> activity log ──────────────────────────┘
```

## Run it

```bash
pip install -r requirements.txt
uvicorn skywatch.server:app --port 8000      # open http://localhost:8000
pip install -r requirements-dev.txt && pytest # 79 tests
```

Open the page and the simulated day (00:00 to 23:59, 9 patrols) starts playing. Use **Skip to end**, click the timeline to jump to any time, or open **Inject a frame or a fault** to type your own frame ("Person climbing rear fence") or break the drone (battery 12%, GPS lost, leaves geofence).

## Version 2 upgrades

- **Smooth motion.** The drone, its field-of-view circle, its trail, every tracked object and the timeline playhead are eased every animation frame, so movement stays continuous at any playback speed. Seeks and resets snap instead of gliding. Reduced-motion users get no easing.
- **Live camera panel.** A simulated top-down feed with track-ID boxes, night mode, a REC/altitude/battery HUD and a standby screen when docked.
- **Three days to test on.** Standard (break-in and fire), Quiet (the agent must stay silent) and Busy (hourly patrols, hundreds of captions, two incidents hidden in the noise).
- **Typo-tolerant detector** and crash-proof ingestion (fuzz-tested with random, unicode and adversarial text).
- **Accuracy tab and `python -m skywatch.evaluate`.** 57 hand-written captions and 20 alert scenarios, written separately from the simulator. Current result: caption F1 0.99 (55 of 57 pass), alert scenarios 20 of 20. The two failures are listed openly (two people with different roles in one sentence, and a clause that moves to a second place).
- **Hardening.** Per-IP rate limits (429), body size limit, gzip, security headers, idle-session expiry, a resync when the server restarts, and automatic retry with backoff in the browser.
- **Day report** (`/api/report`): a printable HTML summary with every dynamic string escaped. Optional alert sound and an "unacknowledged for N min" badge on high and critical alerts.
- Speed: a 513-tick busy day is ingested in about 0.2 s; questions answer in under 20 ms.

## Analyze a real video

Click **Analyze a video**, pick an MP4 or WebM, and choose how many frames to sample (4 to 60), the site clock it starts at, the minutes between frames and where the camera is. The browser pulls evenly spaced frames out of the video and shrinks them (the video itself never leaves the browser). The server asks a vision model to describe each frame in plain words; that text then goes through the same detector, tracker, rules and index as the simulated day, so logs, alerts, the frame index, the summary and the question box all work on your video. The frame dialog shows the real image next to what the analyst saw in it.

Set one environment variable on the server:

| Variable | Meaning |
| --- | --- |
| `OPENAI_API_KEY` | Turns video analysis on (OpenAI first). `ANTHROPIC_API_KEY` works too, as a fallback. |
| `SKYWATCH_VISION_MODEL` | Optional. Default `gpt-4o-mini` (OpenAI) or `claude-haiku-5-5` (Anthropic). |
| `SKYWATCH_VISION_DETAIL` | Optional. `auto` (default), `low` (cheapest) or `high`. |
| `SKYWATCH_MAX_VIDEO_FRAMES` | Optional. Frames allowed per visitor session, default 90. |
| `SKYWATCH_MAX_VIDEO_FRAMES_PER_DAY` | Optional. Frames allowed per day across all visitors, default 600. This protects your API credit on a public link. |

Never put the key in the code or a zip. Set it in the host's dashboard. Without a key the rest of the app works and the dialog explains that video analysis is not switched on.

## Deploy

* **Render**: push this folder to GitHub, create a *Blueprint* from `render.yaml` (free plan works).
* **Hugging Face Spaces**: create a *Docker* Space and push this folder. The README front matter already sets `sdk: docker` and `app_port: 7860`.
* Anything that runs a container works: `docker build -t skywatch . && docker run -p 8000:7860 skywatch`.

Keep it to **one worker**: each visitor's session lives in memory (up to 80 sessions, oldest evicted first). Each visitor gets their own independent session, so reviewers cannot interfere with each other.

Optional: set `ANTHROPIC_API_KEY` (and `SKYWATCH_LLM_MODEL`) and Claude polishes the one-sentence summary and answers questions the index cannot. The app is fully functional without it, and any LLM failure silently falls back to the built-in answer.

## What is in the box

| Piece | File | Notes |
|---|---|---|
| Frame detector | `detector.py`, `ontology.py` | Reads a frame description into structured detections (vehicle make/colour/plate, person role/clothing, hazards, activities). A VLM captioner can replace the text input without touching anything downstream. |
| Context memory | `tracker.py` | One identity per object for the whole day; entries, exits, runs and dwell time. This is how "the hooded person from 00:01 is back at 23:08" works. |
| Rule engine | `rules.py` | 22 rules across security, safety and drone health. Severity depends on time of day and zone. One incident raises one alert and re-raises only on escalation. |
| Frame index | `store.py` | SQLite with FTS5. Every frame, detection, log line, alert and telemetry sample is timestamped and queryable by object, zone and time. |
| Analyst agent | `agent.py`, `llm.py` | Parses time ("at midnight", "between 12 and 13", "after 11pm"), place and object; follow-ups ("and after 11pm?", "when did it leave?"); one-sentence summary. |
| Simulator | `scenario.py` | A deterministic day: routine deliveries and patrols plus a midnight loiterer, repeat truck visits, an unattended bag, a night break-in and a fire. |
| API + dashboard | `server.py`, `static/` | FastAPI plus a no-build-step dashboard (24-hour timeline, site plan, battery chart, alerts, log, frame index, objects, Q&A). |

Expected output style, all produced by the code:

```
Log    Blue Ford F150 spotted at garage, 12:00.
Alert  Person in dark hoodie loitering at main gate, 00:01.
Index  "show all truck events"  ->  17 events for Blue Ford F150 and White Tata Ace, each linked to its frame
```

## Design decisions

* **Text frames behind an adapter.** The brief allows simulated frames. Detection is isolated in one module, so a vision model that writes captions can feed the same pipeline.
* **Rules for alerts, language model optional.** Alerts must be instant, repeatable and testable, so they are deterministic. The LLM is only used where judgement over language helps (summary polish, open questions).
* **Context-aware severity.** The same loitering is a warning at noon, high at midnight, and one level higher in a restricted zone.
* **No alert spam.** Alerts are grouped into families (entity plus zone run); a family only fires again when severity rises or a new reason appears.
* **Honest limits.** The text detector is vocabulary-based, identity matching uses colour/make/plate/clothing (not appearance embeddings), and positions are simulated. These are the first things to replace with a VLM and a re-identification model.

## Tests

`pytest` runs 79 tests: detector parsing, pipeline behaviour (truck logging, midnight alerts, escalation, identity, drone faults), the index, the agent, the API, and a full-day regression of the scenario.
