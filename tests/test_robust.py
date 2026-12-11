import random
import string
import time

import pytest
from fastapi.testclient import TestClient

from skywatch import evaluate, scenario, server
from skywatch.detector import detect, normalize
from skywatch.pipeline import Session


@pytest.fixture
def client():
    server._BUCKETS.clear()
    return TestClient(server.app)


def test_typos_are_repaired():
    assert "loitering" in normalize("person loiterng near gate")
    assert "guard" in normalize("security gaurd")
    kinds = {(d.kind, d.type) for d in detect("Persn loiterng near main gate")}
    assert ("person", "person") in kinds


def test_normalize_leaves_clean_text_alone():
    t = "Blue Ford F150 parked at garage."
    assert normalize(t) == t


def test_fuzz_never_crashes_and_stays_fast():
    rnd = random.Random(1)
    alphabet = string.printable + "éüñ日本語🚚​\x00"
    t0 = time.perf_counter()
    for _ in range(400):
        txt = "".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 600)))
        detect(txt)
    adversarial = ["a" * 600, "person " * 90, ("truck, " * 80), "(" * 300, "\\" * 300, "." * 600, "near " * 120]
    for txt in adversarial:
        detect(txt)
    assert time.perf_counter() - t0 < 8


def test_session_survives_garbage_frames():
    s = Session()
    for i, txt in enumerate(["\x00\x01", "🚚" * 300, "", "   ", "x" * 5000]):
        s.ingest(i, text=txt)
    r = s.ingest(10, text="Person climbing the rear fence", location="rear fence")
    assert any(a["rule_id"] == "SEC-04" for a in r["alerts"])


@pytest.mark.parametrize("name", list(scenario.SCENARIOS))
def test_every_scenario_runs(name):
    s = Session()
    for t in scenario.build_day(name):
        s.ingest(t["minute"], text=t["text"], telemetry=t["telemetry"])
    assert s.store.counts()["frames"] > 100


def test_quiet_day_is_silent_and_busy_day_finds_hidden_incidents():
    def run(name):
        s = Session()
        for t in scenario.build_day(name):
            s.ingest(t["minute"], text=t["text"], telemetry=t["telemetry"])
        return s.store.alerts(limit=5000)
    assert [a for a in run("quiet") if a["severity"] in ("high", "critical")] == []
    busy = run("busy")
    assert any(a["rule_id"] == "SEC-07" for a in busy)                     # unattended backpack
    assert any(a["severity"] in ("high", "critical") and 19 * 60 <= a["minute"] <= 21 * 60 + 30 for a in busy)


def test_entity_positions_and_scenario_endpoint(client):
    sid = "robust01"
    client.post(f"/api/step?sid={sid}", json={"until": "15:10"})
    st = client.get(f"/api/state?sid={sid}").json()
    assert st["present"] and all("x" in p and "y" in p for p in st["present"])
    old = st["epoch"]
    r = client.post(f"/api/scenario?sid={sid}", json={"name": "quiet"}).json()
    assert r["scenario"] == "quiet" and r["pos"] == 0 and r["epoch"] != old
    assert client.post(f"/api/scenario?sid={sid}", json={"name": "nope"}).status_code == 422


def test_report_escapes_html(client):
    sid = "robust02"
    client.post(f"/api/ingest?sid={sid}", json={"time": "02:00", "text": "<script>alert(1)</script> person loitering near main gate"})
    client.post(f"/api/step?sid={sid}", json={"n": 3})
    h = client.get(f"/api/report?sid={sid}")
    assert h.status_code == 200 and "<script>alert" not in h.text


def test_rate_limit_and_body_limit(client):
    assert client.post("/api/ingest?sid=robust03", content=b"x" * 70000, headers={"content-type": "application/json"}).status_code == 413
    codes = [client.post("/api/ask?sid=robust03", json={"question": "summary"}).status_code for _ in range(120)]
    assert 429 in codes and codes[0] == 200
    assert client.get("/api/health").headers["x-content-type-options"] == "nosniff"


def test_session_ttl_purges_idle(client):
    client.get("/api/state?sid=robust04")
    server._SESSIONS["robust04"].touched -= server.SESSION_TTL + 5
    client.get("/api/state?sid=robust05")
    assert "robust04" not in server._SESSIONS


def test_eval_meets_floor():
    r = evaluate.run(cached=False)
    assert r["frames"]["metrics"]["f1"] >= 0.95
    assert r["alerts"]["metrics"]["pass_rate"] >= 0.95
