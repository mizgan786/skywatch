import base64
import io
import json
import urllib.error

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from skywatch import llm, server


def jpeg(w=64, h=40, color=(120, 90, 60)):
    b = io.BytesIO()
    Image.new("RGB", (w, h), color).save(b, "JPEG")
    return "data:image/jpeg;base64," + base64.b64encode(b.getvalue()).decode()


class FakeVision(llm.Vision):
    def __init__(self, captions):
        super().__init__()
        self.provider, self.model, self.captions, self.calls = "openai", "fake", list(captions), 0

    def caption(self, url):
        llm.parse_data_url(url)
        self.calls += 1
        return self.captions[(self.calls - 1) % len(self.captions)]


@pytest.fixture
def client(monkeypatch):
    server._BUCKETS.clear()
    server._DAILY.update(day="", n=0)
    monkeypatch.setattr(server, "VISION", FakeVision(["No activity detected.", "Person in dark hoodie climbing the fence."]))
    return TestClient(server.app)


def test_data_url_validation():
    assert llm.parse_data_url(jpeg())[0] == "image/jpeg"
    for bad in ["", "hello", "data:text/html;base64,PGI+", "data:image/jpeg;base64,!!!!",
                "data:image/jpeg;base64," + base64.b64encode(b"not an image at all").decode()]:
        with pytest.raises(llm.VisionError):
            llm.parse_data_url(bad)
    big = "data:image/jpeg;base64," + base64.b64encode(b"\xff\xd8\xff" + b"0" * 1_300_000).decode()
    with pytest.raises(llm.VisionError) as e:
        llm.parse_data_url(big)
    assert e.value.status == 413


def test_video_flow_creates_alerts_and_index(client):
    sid = "video001"
    assert client.get(f"/api/video/status?sid={sid}").json()["available"]
    assert client.post(f"/api/video/frame?sid={sid}", json={"time": "09:00", "image": jpeg()}).status_code == 409
    client.post(f"/api/video/start?sid={sid}")
    r1 = client.post(f"/api/video/frame?sid={sid}", json={"time": "02:00", "image": jpeg(), "location": "rear fence"}).json()
    assert r1["caption"] == "No activity detected." and r1["tick"]["alerts"] == []
    r2 = client.post(f"/api/video/frame?sid={sid}", json={"time": "02:01", "image": jpeg(), "location": "rear fence"}).json()
    assert any(a["rule_id"] == "SEC-04" for a in r2["tick"]["alerts"])
    st = client.get(f"/api/state?sid={sid}").json()
    assert st["scenario"] == "video" and st["counts"]["frames"] == 2
    frames = client.get(f"/api/frames?sid={sid}&obj=person").json()
    assert frames["total"] >= 1
    ans = client.post(f"/api/ask?sid={sid}", json={"question": "show all person events"}).json()
    assert "climbing" in json.dumps(ans).lower()


def test_rejects_garbage_and_bad_time(client):
    sid = "video002"
    client.post(f"/api/video/start?sid={sid}")
    assert client.post(f"/api/video/frame?sid={sid}", json={"time": "02:00", "image": "data:image/jpeg;base64,AAAA"}).status_code in (413, 422)
    assert client.post(f"/api/video/frame?sid={sid}", json={"time": "25:99", "image": jpeg()}).status_code == 422


def test_not_configured_returns_clear_503(monkeypatch):
    server._BUCKETS.clear()
    monkeypatch.setattr(server, "VISION", llm.Vision.__new__(llm.Vision))
    server.VISION.provider = None
    c = TestClient(server.app)
    assert c.get("/api/video/status?sid=video003").json()["available"] is False
    r = c.post("/api/video/frame?sid=video003", json={"time": "09:00", "image": jpeg()})
    assert r.status_code == 503 and "OPENAI_API_KEY" in r.json()["detail"]


def test_session_and_daily_caps(client, monkeypatch):
    monkeypatch.setattr(server, "VIDEO_FRAMES_PER_SESSION", 2)
    sid = "video004"
    client.post(f"/api/video/start?sid={sid}")
    codes = [client.post(f"/api/video/frame?sid={sid}", json={"time": f"09:0{i}", "image": jpeg()}).status_code for i in range(3)]
    assert codes == [200, 200, 429]
    monkeypatch.setattr(server, "VIDEO_FRAMES_PER_SESSION", 90)
    monkeypatch.setattr(server, "VIDEO_FRAMES_PER_DAY", 1)
    client.post("/api/video/start?sid=video005")
    r = client.post("/api/video/frame?sid=video005", json={"time": "09:00", "image": jpeg()})
    assert r.status_code == 429 and "daily" in r.json()["detail"]


def test_openai_request_shape_and_error_mapping(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-secret")
    v = llm.Vision()
    seen = {}

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps({"choices": [{"message": {"content": "**Blue** truck at the gate.\n"}}]}).encode()

    def fake_open(req, timeout=0):
        seen["url"], seen["auth"], seen["body"] = req.full_url, req.headers.get("Authorization"), json.loads(req.data)
        return R()
    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_open)
    assert v.caption(jpeg()) == "Blue truck at the gate."
    assert seen["url"].startswith("https://api.openai.com/") and seen["auth"] == "Bearer sk-test-secret"
    content = seen["body"]["messages"][1]["content"]
    assert content[1]["type"] == "image_url" and content[1]["image_url"]["url"].startswith("data:image/jpeg")

    def boom(req, timeout=0):
        raise urllib.error.HTTPError(req.full_url, 401, "bad", {}, None)
    monkeypatch.setattr(llm.urllib.request, "urlopen", boom)
    with pytest.raises(llm.VisionError) as e:
        v.caption(jpeg())
    assert "sk-test-secret" not in str(e.value) and "key" in str(e.value).lower()


def test_csp_allows_uploaded_video_playback(client):
    csp = client.get("/api/health").headers["content-security-policy"]
    assert "media-src 'self' blob:" in csp and "blob:" in csp.split("img-src")[1]
