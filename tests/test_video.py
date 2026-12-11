import json

import pytest
from fastapi.testclient import TestClient

from skywatch import llm as llm_mod, server, video
from skywatch.llm import LLM, LLMError
from .helpers import FRAME_JSON, JPEG, JPEG_URL, FakeAnthropic

client = TestClient(server.app)


@pytest.fixture
def fake(monkeypatch):
    f = FakeAnthropic()
    monkeypatch.setattr(llm_mod, "API_URL", f.url)
    server.llm.key = "test-key"
    yield f
    f.close()
    server.llm.key = ""


# ---------------------------------------------------------------- parsing
def test_parse_plain_and_fenced_json():
    a = video.parse_frame_json(FRAME_JSON)
    b = video.parse_frame_json("```json\n" + FRAME_JSON + "\n```")
    c = video.parse_frame_json("Here you go: " + FRAME_JSON + " thanks")
    assert a == b == c and a["concern"] == "high" and a["subjects"][0]["kind"] == "person"


def test_parse_coerces_bad_values():
    r = video.parse_frame_json(json.dumps({"description": "x", "concern": "SEVERE!!", "subjects": [
        {"kind": "spaceship", "label": "thing"}, {"kind": "person"}, "junk"],
        "concern_reason": "ignored when none", "recommended_action": "ignored"}))
    assert r["concern"] == "none" and r["concern_reason"] == "" and r["recommended_action"] == ""
    assert r["subjects"] == [{"kind": "object", "label": "thing", "activity": ""}]


@pytest.mark.parametrize("bad", ["", "no json here", "[1,2]", "{broken"])
def test_parse_rejects_garbage(bad):
    with pytest.raises(ValueError):
        video.parse_frame_json(bad)


def test_decode_image_validation():
    assert video.decode_image(JPEG_URL) == JPEG
    for bad in ["", "data:image/jpeg;base64,@@@", "data:text/plain;base64,aGVsbG8="]:
        with pytest.raises(ValueError):
            video.decode_image(bad)
    big = "data:image/jpeg;base64," + __import__("base64").b64encode(b"\xff\xd8\xff" + b"0" * 2_100_000).decode()
    with pytest.raises(ValueError):
        video.decode_image(big)


def test_fmt_t():
    assert [video.fmt_t(x) for x in (0, 54, 61, 3600, 3725)] == ["0:00", "0:54", "1:01", "1:00:00", "1:02:05"]


# ---------------------------------------------------------------- end to end through a fake model API
def test_frame_endpoint_sends_image_and_context(fake):
    r = client.post("/api/video/frame", json={"image": JPEG_URL, "t": 12, "context": "night yard", "prev": "van"})
    assert r.status_code == 200 and r.json()["concern"] == "high"
    req = fake.requests[0]
    assert req["key"] == "test-key"
    blocks = req["body"]["messages"][0]["content"]
    assert blocks[0]["type"] == "image" and blocks[0]["source"]["media_type"] == "image/jpeg"
    assert "0:12" in blocks[1]["text"] and "night yard" in blocks[1]["text"] and "van" in blocks[1]["text"]


def test_frame_retries_once_on_bad_json(fake):
    fake.replies = ["sorry, I cannot do JSON", FRAME_JSON]
    assert client.post("/api/video/frame", json={"image": JPEG_URL, "t": 1}).status_code == 200
    assert len(fake.requests) == 2


def test_frame_gives_clear_error_when_model_keeps_failing(fake):
    fake.replies = ["nope", "still nope"]
    r = client.post("/api/video/frame", json={"image": JPEG_URL, "t": 1})
    assert r.status_code == 502 and "usable description" in r.json()["detail"]


def test_no_api_key_is_a_clear_503():
    server.llm.key = ""
    r = client.post("/api/video/frame", json={"image": JPEG_URL, "t": 1})
    assert r.status_code == 503 and "OPENAI_API_KEY" in r.json()["detail"]
    assert client.get("/api/config").json()["llm"] is False


def test_rejected_key_is_503(monkeypatch):
    f = FakeAnthropic(status=401)
    monkeypatch.setattr(llm_mod, "API_URL", f.url)
    server.llm.key = "bad"
    try:
        r = client.post("/api/video/frame", json={"image": JPEG_URL, "t": 1})
        assert r.status_code == 503 and "rejected" in r.json()["detail"]
    finally:
        f.close(); server.llm.key = ""


def test_bad_image_is_422_not_500(fake):
    assert client.post("/api/video/frame", json={"image": "data:image/jpeg;base64,@@", "t": 1}).status_code == 422


# ---------------------------------------------------------------- no length limits
def test_summary_of_a_three_hour_video_uses_chunked_summaries(fake):
    frames = [{"t": i * 5, "d": "Empty yard, nothing moving across the gravel and fence line. " * 3, "c": "none", "r": ""}
              for i in range(2200)]                                  # 3h20m sampled every 5 s
    fake.replies = []                                               # default reply is fine for every call
    r = client.post("/api/video/summary", json={"frames": frames, "duration": 11000})
    assert r.status_code == 200 and r.json()["summary"]
    assert len(fake.requests) > 2                                   # chunk calls plus the final one
    last = fake.requests[-1]["body"]["messages"][0]["content"]
    assert len(last) < 60_000                                       # final prompt stays inside the budget


def test_ask_selects_relevant_frames_when_too_long(fake):
    frames = [{"t": i, "d": f"Quiet frame number {i} with only gravel visible in the scene today", "c": "none", "r": ""}
              for i in range(3000)]
    frames[1234]["d"] = "A red tractor drives through the gate"
    fake.replies = ["The tractor appears at 20:34."]
    r = client.post("/api/video/ask", json={"question": "When did the red tractor come?", "frames": frames})
    assert r.status_code == 200
    sent = fake.requests[0]["body"]["messages"][0]["content"]
    assert "red tractor" in sent and len(sent) < 65_000


def test_ask_with_no_frames():
    server.llm.key = "k"
    try:
        r = client.post("/api/video/ask", json={"question": "anything?", "frames": []})
        assert "no analysed frames" in r.json()["answer"]
    finally:
        server.llm.key = ""


# ---------------------------------------------------------------- guards
def test_frame_body_limit_is_big_enough_for_a_real_frame_but_not_unbounded():
    assert server.MAX_BODY_FRAME >= 1_000_000
    r = client.post("/api/video/frame", content=b"x" * (server.MAX_BODY_FRAME + 10),
                    headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_rate_limit(monkeypatch):
    monkeypatch.setattr(server, "RATE_FRAMES_PER_MIN", 3)
    server._HITS.clear()
    codes = [client.post("/api/video/frame", json={"image": "x"}, headers={"x-forwarded-for": "9.9.9.9"}).status_code
             for _ in range(5)]
    assert codes[-1] == 429 and 429 not in codes[:3]
    server._HITS.clear()


def test_front_page_is_the_video_analyzer_with_no_simulator():
    html = client.get("/").text
    assert "Drop a video" in html and 'id="file"' in html
    for gone in ("Replay day", "Skip to end", "Standard day", "Inject a frame", "Site plan", "Northgate"):
        assert gone not in html
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/api/scenarios").status_code == 404
    assert client.get("/").headers["x-content-type-options"] == "nosniff"


# ---------------------------------------------------------------- OpenAI provider
@pytest.fixture
def openai_fake(monkeypatch):
    f = FakeAnthropic()
    monkeypatch.setattr(llm_mod, "OPENAI_URL", f.openai_url)
    old = (server.llm.provider, server.llm.model, dict(server.llm.keys))
    server.llm.provider, server.llm.model = "openai", "gpt-4o-mini"
    server.llm.keys = {"anthropic": "", "openai": "sk-test"}
    yield f
    f.close()
    server.llm.provider, server.llm.model, server.llm.keys = old


def test_openai_frame_request_shape_and_parsing(openai_fake):
    r = client.post("/api/video/frame", json={"image": JPEG_URL, "t": 12, "context": "night yard"})
    assert r.status_code == 200 and r.json()["concern"] == "high"
    req = openai_fake.requests[0]
    assert req["auth"] == "Bearer sk-test"
    body = req["body"]
    assert body["model"] == "gpt-4o-mini" and "max_completion_tokens" in body and "max_tokens" not in body
    assert body["messages"][0]["role"] == "system"
    parts = body["messages"][1]["content"]
    assert parts[0]["type"] == "image_url" and parts[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
    assert "night yard" in parts[1]["text"]


def test_openai_summary_and_ask(openai_fake):
    openai_fake.replies = ["Summary text.", "Answer at 0:05."]
    f = [{"t": 5, "d": "A van arrives", "c": "none", "r": ""}]
    assert client.post("/api/video/summary", json={"frames": f, "duration": 10}).json()["summary"] == "Summary text."
    assert client.post("/api/video/ask", json={"question": "van?", "frames": f}).json()["answer"] == "Answer at 0:05."


@pytest.mark.parametrize("status,code,needle", [(401, "", "rejected"), (404, "", "SKYWATCH_LLM_MODEL"),
                                                 (429, "insufficient_quota", "out of credit")])
def test_openai_errors_are_readable_and_not_retried(monkeypatch, status, code, needle):
    f = FakeAnthropic(status=status, code=code)
    monkeypatch.setattr(llm_mod, "OPENAI_URL", f.openai_url)
    old = (server.llm.provider, dict(server.llm.keys))
    server.llm.provider, server.llm.keys = "openai", {"anthropic": "", "openai": "sk-x"}
    try:
        r = client.post("/api/video/frame", json={"image": JPEG_URL, "t": 1})
        assert r.status_code == 503 and needle in r.json()["detail"]
        assert len(f.requests) == 1
    finally:
        f.close(); server.llm.provider, server.llm.keys = old


def test_provider_selection_from_environment(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "SKYWATCH_PROVIDER", "SKYWATCH_LLM_MODEL"):
        monkeypatch.delenv(k, raising=False)
    assert LLM().available is False
    monkeypatch.setenv("OPENAI_API_KEY", "sk-1")
    a = LLM(); assert (a.provider, a.model, a.available) == ("openai", "gpt-4o-mini", True)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant")
    assert LLM().provider == "anthropic"                       # both set: Anthropic unless told otherwise
    monkeypatch.setenv("SKYWATCH_PROVIDER", "openai")
    monkeypatch.setenv("SKYWATCH_LLM_MODEL", "my-model")
    b = LLM(); assert (b.provider, b.model) == ("openai", "my-model")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")                # blank var (e.g. Render placeholder) counts as unset
    monkeypatch.delenv("SKYWATCH_PROVIDER"); monkeypatch.delenv("SKYWATCH_LLM_MODEL")
    assert LLM().provider == "openai"
