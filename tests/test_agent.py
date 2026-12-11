import pytest

from skywatch.agent import Agent, parse_windows
from skywatch.pipeline import Session
from skywatch.scenario import build_day


@pytest.fixture(scope="module")
def agent():
    s = Session()
    for tick in build_day():
        s.ingest(tick["minute"], text=tick["text"], telemetry=tick["telemetry"])
    return Agent(s)


def test_time_parsing():
    assert parse_windows("what happened at midnight")[0] == [(0, 10), (1430, 1439)]
    assert parse_windows("between 12:00 and 13:00")[0] == [(720, 780)]
    assert parse_windows("anything after 11pm")[0] == [(1380, 1439)]
    assert parse_windows("between 10pm and 2am")[0] == [(0, 120), (1320, 1439)]
    assert parse_windows("in the morning")[0] == [(300, 720)]
    assert parse_windows("how many trucks") == ([], "")
    assert parse_windows("2 trucks and 3 people")[0] == []


def test_show_all_truck_events(agent):
    r = agent.ask("show all truck events")
    assert r["intent"] == "events" and "Blue Ford F150" in r["answer"] and "White Tata Ace" in r["answer"]


def test_what_objects_were_in_the_video(agent):
    r = agent.ask("What objects were in the video?")
    assert r["intent"] == "inventory"
    for name in ("Blue Ford F150", "Person in dark hoodie", "Stray dog", "Fire"):
        assert name in r["answer"]


def test_counting_entries(agent):
    r = agent.ask("How many times did the blue Ford F150 enter?")
    assert "3 times" in r["answer"] and "11:56" in r["answer"]


def test_alerts_at_midnight(agent):
    r = agent.ask("what alerts were raised at midnight?")
    texts = [x["text"] for x in r["results"]]
    assert "Person in dark hoodie loitering at main gate, 00:01." in texts


def test_severity_filter(agent):
    r = agent.ask("show critical alerts")
    assert r["results"] and all(x["severity"] == "critical" for x in r["results"])


def test_follow_up_keeps_context(agent):
    agent.ask("how many times did the blue ford f150 enter?")
    r = agent.ask("when did it leave?")
    assert r["intent"] == "status" and "Blue Ford F150" in r["answer"]
    agent.ask("what alerts were raised at midnight?")
    r = agent.ask("and after 11pm?")
    assert r["intent"] == "alerts" and r["results"] and all(x["minute"] >= 1380 for x in r["results"])


def test_status_of_person(agent):
    r = agent.ask("is the person in the dark hoodie still on site?")
    assert "left the property" in r["answer"]


def test_drone_question(agent):
    assert "battery" in agent.ask("what is the drone battery?")["answer"].lower()


def test_summary_is_one_sentence_naming_the_incidents(agent):
    text = agent.summary()["text"]
    assert "\n" not in text and text.endswith(".") and text.count(". ") == 0
    assert "hoodie" in text and "Fire" in text


def test_unknown_question_is_handled_politely(agent):
    r = agent.ask("blorp zorp")
    assert "couldn't find" in r["answer"] and r["results"] == []


def test_empty_session_and_empty_question():
    a = Agent(Session())
    assert "No frames" in a.ask("show all trucks")["answer"]
    assert a.ask("   ")["intent"] == "help"
