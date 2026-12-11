from fastapi.testclient import TestClient

from skywatch.server import app

c = TestClient(app)


def test_step_and_state():
    r = c.post("/api/step?sid=api-test-1", json={"until": "00:10"}).json()
    assert len(r["ticks"]) == 11 and r["state"]["threat"] == "critical"
    assert any(a["severity"] == "critical" for t in r["ticks"] for a in t["alerts"])


def test_sessions_are_isolated():
    c.post("/api/step?sid=api-iso-a", json={"n": 20})
    assert c.get("/api/state?sid=api-iso-b").json()["pos"] == 0


def test_ingest_text_and_validation():
    ok = c.post("/api/ingest?sid=api-test-2", json={"time": "02:00", "text": "Person climbing rear fence"}).json()
    assert ok["tick"]["alerts"]
    assert c.post("/api/ingest?sid=api-test-2", json={"time": "25:00", "text": "x"}).status_code == 422
    assert c.post("/api/ingest?sid=api-test-2", json={"time": "02:00"}).status_code == 422
    assert c.post("/api/ingest?sid=api-test-2", json={"time": "02:00", "telemetry": {"bogus": 1}}).status_code == 422
    assert c.post("/api/ingest?sid=api-test-2", json={"time": "02:00", "telemetry": {"battery": "abc"}}).status_code == 422


def test_injected_telemetry_fault_raises_drone_alert():
    r = c.post("/api/ingest?sid=api-test-3", json={"time": "10:00", "telemetry": {"battery": 10}}).json()
    assert [a["rule_id"] for a in r["tick"]["alerts"]] == ["DRN-01"]


def test_bad_session_id_rejected():
    assert c.get("/api/state?sid=no spaces!").status_code == 400


def test_frames_filters_and_ack_and_export():
    sid = "sid=api-test-4"
    c.post(f"/api/step?{sid}", json={"n": 400})
    assert c.get(f"/api/frames?{sid}&obj=truck").json()["total"] == 12
    assert c.get(f"/api/frames?{sid}&obj=zzz").status_code == 422
    assert c.get(f"/api/frames?{sid}&start=00:00&end=00:10&has_detections=true").json()["total"] >= 4
    aid = c.get(f"/api/alerts?{sid}&severity=critical").json()["alerts"][0]["id"]
    assert c.post(f"/api/alerts/{aid}/ack?{sid}", json={"acked": True}).json() == {"ok": True}
    assert c.get(f"/api/alerts?{sid}&severity=bad").status_code == 422
    assert c.get(f"/api/export?{sid}").json()["alerts"]
    assert c.get(f"/api/frame/999999?{sid}").status_code == 404


def test_ask_endpoint_and_reset():
    sid = "sid=api-test-5"
    c.post(f"/api/step?{sid}", json={"n": 400})
    assert "3 times" in c.post(f"/api/ask?{sid}", json={"question": "how many times did the blue ford f150 enter"}).json()["answer"]
    assert c.post(f"/api/reset?{sid}").json()["pos"] == 0
    assert c.get(f"/api/alerts?{sid}").json()["alerts"] == []
