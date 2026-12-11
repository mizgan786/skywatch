from skywatch.pipeline import Session
from tests.helpers import run, t


def test_truck_is_logged_with_time_and_place():
    s, out = run([(t(12), "Blue Ford F150 parked at garage.", "garage")])
    assert out[t(12)]["logs"][0]["text"] == "Blue Ford F150 spotted at garage, 12:00."


def test_alert_at_midnight_for_loitering_person():
    _, out = run([(1, "Person in dark hoodie loitering near main gate.", "main gate")])
    a = out[1]["alerts"][0]
    assert a["message"] == "Person in dark hoodie loitering at main gate, 00:01."
    assert a["severity"] == "high" and a["rule_id"] == "SEC-01"


def test_same_behaviour_is_less_severe_in_business_hours():
    _, out = run([(t(12), "Person in dark hoodie loitering near main gate.", "main gate")])
    assert out[t(12)]["alerts"][0]["severity"] == "warning"


def test_guard_is_never_alerted_at_night():
    _, out = run([(t(2), "Security guard in uniform patrolling near main gate.", "main gate")])
    assert out[t(2)]["alerts"] == []


def test_one_incident_one_alert_not_one_per_frame():
    frames = [(m, "Person in dark hoodie loitering near main gate.", "main gate") for m in range(1, 9)]
    s, out = run(frames)
    assert sum(len(r["alerts"]) for r in out.values()) == 1


def test_alert_escalates_when_behaviour_gets_worse():
    s, out = run([(1, "Person in dark hoodie loitering near main gate.", "main gate"),
                  (3, "Person in dark hoodie checking the main gate handle.", "main gate")])
    assert [a["severity"] for r in out.values() for a in r["alerts"]] == ["high", "critical"]


def test_identity_persists_across_frames_and_gaps():
    s, _ = run([(t(12), "Blue Ford F150 parked at garage.", "garage"), (t(15), "Blue Ford F150 parked at loading dock.", "loading dock")])
    assert len(s.tracker.entities) == 1
    assert next(iter(s.tracker.entities.values())).sightings == 2


def test_different_vehicles_stay_separate():
    s, _ = run([(t(10), "Blue Ford F150 parked at garage.", "garage"), (t(10, 1), "White Maruti Swift parked at parking lot.", "parking lot")])
    assert len(s.tracker.entities) == 2


def test_repeat_entries_escalate_info_then_warning():
    frames = [(t(9), "Blue Ford F150 enters through main gate.", "gate"), (t(10), "Blue Ford F150 leaves through main gate.", "gate"),
              (t(11), "Blue Ford F150 enters through main gate.", "gate"), (t(12), "Blue Ford F150 leaves through main gate.", "gate"),
              (t(13), "Blue Ford F150 enters through main gate.", "gate")]
    _, out = run(frames)
    sev = [a["severity"] for r in out.values() for a in r["alerts"] if a["rule_id"] == "SEC-06"]
    assert sev == ["info", "warning"]


def test_returning_flagged_person_is_critical():
    _, out = run([(1, "Person in dark hoodie loitering near main gate. Face partly covered.", "main gate"),
                  (3, "Person in dark hoodie checking the main gate handle.", "main gate"),
                  (t(23), "Person in dark hoodie at rear fence.", "rear fence")])
    last = out[t(23)]["alerts"][0]
    assert last["rule_id"] == "SEC-10" and last["severity"] == "critical" and "earlier" in last["detail"]


def test_unattended_object_escalates_with_time():
    frames = [(t(15, m), "Unattended black backpack near parking lot.", "parking lot") for m in (8, 9, 11, 12)]
    _, out = run(frames)
    sev = [a["severity"] for r in out.values() for a in r["alerts"]]
    assert sev == ["warning", "high"]


def test_fire_and_person_down_are_critical():
    _, out = run([(t(14), "Flames visible at storage yard.", "storage yard"), (t(14, 5), "Worker lying on the ground near the loading dock.", "loading dock")])
    assert out[t(14)]["alerts"][0]["severity"] == "critical"
    assert out[t(14, 5)]["alerts"][0]["rule_id"] == "SAF-02"


def test_restricted_zone_intrusion_at_night():
    _, out = run([(t(2), "Person walking in storage yard.", "storage yard")])
    assert out[t(2)]["alerts"][0]["rule_id"] == "SEC-03" and out[t(2)]["alerts"][0]["severity"] == "critical"


def test_ladder_only_counts_where_it_was_seen():
    _, out = run([(t(23), "Person in dark hoodie at rear fence, carrying ladder.", "rear fence"),
                  (t(23, 5), "Person in dark hoodie walking at storage yard.", "storage yard")])
    assert "ladder" not in out[t(23, 5)]["alerts"][0]["message"]
    assert "ladder" not in out[t(23, 5)]["alerts"][0]["detail"]


def test_emergency_responders_are_informational():
    _, out = run([(t(23), "Fire truck arrives at main gate.", "main gate")])
    a = out[t(23)]["alerts"][0]
    assert a["rule_id"] == "SAF-06" and a["severity"] == "info"


# ------------------------------------------------------------- drone telemetry
def tel(**kw):
    base = dict(x=0, y=0, alt=30, speed=5, heading=0, battery=90, sats=14, link=90, wind=3, status="airborne")
    base.update(kw)
    return base


def test_battery_warning_then_critical_each_once():
    s = Session()
    sev = []
    for m, b in enumerate([60, 24, 23, 14, 13, 12]):
        sev += [a["severity"] for a in s.ingest(m, telemetry=tel(battery=b))["alerts"]]
    assert sev == ["warning", "critical"]


def test_geofence_gps_link_wind_altitude():
    s = Session()
    rules = lambda **kw: {a["rule_id"] for a in s.ingest(next(c), telemetry=tel(**kw))["alerts"]}
    c = iter(range(100))
    assert rules(x=120) == {"DRN-02"}
    assert rules(sats=3) == {"DRN-04"}
    assert rules(link=10) == {"DRN-05"}
    assert rules(wind=15) == {"DRN-06"}
    assert rules(alt=80) == {"DRN-03"}
    assert rules() == set()


def test_docked_drone_raises_no_drone_alerts():
    s = Session()
    assert s.ingest(5, telemetry=tel(battery=5, status="docked", alt=0))["alerts"] == []


def test_battery_alert_can_repeat_on_a_new_flight():
    s = Session()
    s.ingest(1, telemetry=tel(battery=20))
    s.ingest(2, telemetry=tel(status="docked", alt=0, battery=100))
    r = s.ingest(3, telemetry=tel(battery=20))
    assert [a["rule_id"] for a in r["alerts"]] == ["DRN-01"]
