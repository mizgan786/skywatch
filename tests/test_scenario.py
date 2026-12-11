import pytest

from skywatch.pipeline import Session
from skywatch.scenario import build_day


@pytest.fixture(scope="module")
def day():
    s = Session()
    for tick in build_day():
        s.ingest(tick["minute"], text=tick["text"], telemetry=tick["telemetry"])
    return s


def test_day_is_deterministic():
    assert build_day() == build_day()


def test_routine_business_hours_are_quiet(day):
    noisy = [a for a in day.store.alerts() if 9 * 60 <= a["minute"] < 14 * 60 and a["severity"] != "info"]
    assert noisy == []


def test_headline_incidents_are_caught(day):
    msgs = [a["message"] for a in day.store.alerts()]
    assert "Person in dark hoodie loitering at main gate, 00:01." in msgs
    assert any("returned after an earlier alert" in m for m in msgs)
    assert "Fire detected at storage yard, 23:25." in msgs
    assert any(a["rule_id"] == "SEC-04" and a["severity"] == "critical" for a in day.store.alerts())


def test_alert_volume_is_sane(day):
    n = len(day.store.alerts())
    assert 15 <= n <= 35


def test_intruder_is_one_identity_all_day(day):
    hoodies = [e for e in day.tracker.entities.values() if "hoodie" in e.label.lower()]
    assert len(hoodies) == 1 and hoodies[0].sightings >= 10


def test_battery_alerts_only_at_end_of_incident_patrol(day):
    bat = [a for a in day.store.alerts() if a["rule_id"] == "DRN-01"]
    assert [a["severity"] for a in bat] == ["warning", "critical"] and bat[0]["minute"] > 23 * 60
