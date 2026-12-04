"""End-to-end through HTTP, against the demo data."""

import re
from uuid import uuid4
from datetime import date

import pytest
from fastapi.testclient import TestClient

import db
import seed
import web

TODAY = date(2026, 12, 3)


@pytest.fixture
def client(tmp_path):
    path = tmp_path / "test.db"
    with db.session(path) as conn:
        db.init(conn)
        seed.seed_if_empty(conn, TODAY)
    return TestClient(web.create_app(path, today=lambda: TODAY))


def fleet_badges(client):
    """{tail: 'GROUNDED' | 'CLEARED'} as shown on the fleet board."""
    html = client.get("/").text
    rows = re.findall(r'badge (?:grounded|cleared)">(\w+)</span>.*?<strong>(N\d+TG)</strong>', html, re.S)
    return {tail: badge for badge, tail in rows}


def writeup_id(client, title):
    html = client.get("/").text + "".join(client.get(f"/aircraft/{i}").text for i in range(1, 6))
    return int(re.search(r'/writeups/(\d+)">(?:#\d+ )?' + re.escape(title), html).group(1))


def test_seed_shows_every_case(client):
    assert fleet_badges(client) == {
        "N101TG": "CLEARED",   # high issue resolved last week
        "N102TG": "CLEARED",   # only medium/low, one overdue
        "N103TG": "GROUNDED",  # high, unscheduled
        "N104TG": "GROUNDED",  # high, scheduled tomorrow
        "N105TG": "GROUNDED",  # two highs, one still open
    }
    html = client.get("/").text
    assert "1 overdue" in html and "3 of 5" in html


def test_seed_runs_only_once(tmp_path):
    with db.session(tmp_path / "x.db") as conn:
        db.init(conn)
        assert seed.seed_if_empty(conn, TODAY) is True
        assert seed.seed_if_empty(conn, TODAY) is False


def test_report_high_grounds_then_schedule_and_resolve_clears(client):
    r = client.post("/writeups", data={"form_token": uuid4().hex, "aircraft_id": "1", "title": "Smoke smell in cabin",
                                       "severity": "high", "reported_by": "1"})
    assert r.status_code == 200 and "Smoke smell in cabin" in r.text
    wid = int(str(r.url).rsplit("/", 1)[1])
    assert fleet_badges(client)["N101TG"] == "GROUNDED"

    r = client.post(f"/writeups/{wid}/resolve", data={"resolved_by": "3", "notes": "fixed"})
    assert r.status_code == 409 and "Schedule the repair" in r.text
    assert fleet_badges(client)["N101TG"] == "GROUNDED"

    client.post(f"/writeups/{wid}/schedule", data={"scheduled_for": "2026-12-03", "actor_id": "3"})
    assert fleet_badges(client)["N101TG"] == "GROUNDED"

    r = client.post(f"/writeups/{wid}/resolve", data={"resolved_by": "3", "notes": "Replaced pack filter"})
    assert r.status_code == 200 and "Replaced pack filter" in r.text
    assert fleet_badges(client)["N101TG"] == "CLEARED"

    r = client.post(f"/writeups/{wid}/resolve", data={"resolved_by": "3", "notes": "again"})
    assert r.status_code == 409


def test_raising_severity_grounds(client):
    wid = writeup_id(client, "Cabin PA inaudible")
    client.post(f"/writeups/{wid}/severity", data={"severity": "high", "actor_id": "4"})
    assert fleet_badges(client)["N102TG"] == "GROUNDED"


def test_downgrade_is_rejected(client):
    wid = writeup_id(client, "Cracked first officer side window")
    r = client.post(f"/writeups/{wid}/severity", data={"severity": "low", "actor_id": "4"})
    assert r.status_code == 422 and "only be raised" in r.text
    assert fleet_badges(client)["N103TG"] == "GROUNDED"


def test_missing_severity_rerenders_form_with_input(client):
    r = client.post("/writeups", data={"form_token": uuid4().hex, "aircraft_id": "2", "title": "Loose panel", "reported_by": "1"})
    assert r.status_code == 422
    assert "Choose a severity" in r.text and 'value="Loose panel"' in r.text


def test_not_found_pages(client):
    assert client.get("/aircraft/999").status_code == 404
    assert client.get("/writeups/999").status_code == 404
    assert client.post("/writeups/999/resolve", data={"resolved_by": "3", "notes": "x"}).status_code == 404
