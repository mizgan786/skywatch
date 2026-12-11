from skywatch import ontology as O
from skywatch.scenario import build_day
from tests.helpers import t
from skywatch.pipeline import Session
import pytest


@pytest.fixture(scope="module")
def day():
    s = Session()
    for tick in build_day():
        s.ingest(tick["minute"], text=tick["text"], telemetry=tick["telemetry"])
    return s


def test_every_frame_is_indexed_with_a_timestamp(day):
    frames = day.store.frames(limit=5000)
    assert len(frames) == 253 and all(f["ts"].startswith("2026-12-10T") for f in frames)


def test_query_by_object_truck(day):
    rows = day.store.query_detections(O.parse_object_phrase("show all truck events"))
    labels = {r["label"] for r in rows}
    assert labels == {"Blue Ford F150", "White Tata Ace"}


def test_query_by_colour_and_model(day):
    rows = day.store.query_detections(O.parse_object_phrase("blue ford f150"))
    assert rows and {r["label"] for r in rows} == {"Blue Ford F150"}
    assert not day.store.query_detections(O.parse_object_phrase("red truck"))


def test_query_by_time_window(day):
    rows = day.store.query_detections(O.parse_object_phrase("people"), start=0, end=10)
    assert rows and all(r["minute"] <= 10 for r in rows)


def test_full_text_search_over_descriptions(day):
    ids = day.store.fts("ladder")
    assert ids and all("ladder" in day.store.frame(i)["text"].lower() for i in ids)


def test_frame_lookup_returns_detections_alerts_and_logs(day):
    fid = day.store.fts("climbing")[0]
    f = day.store.frame(fid)
    assert f["detections"] and f["alerts"] and f["logs"]
