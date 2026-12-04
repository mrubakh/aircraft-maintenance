"""Event log: every change is recorded with who and when, atomically, and never edited."""

import re
import sqlite3
from uuid import uuid4
from datetime import date

import pytest
from fastapi.testclient import TestClient

import db
import seed
import web
from lifecycle import (ConflictError, ValidationError, create_writeup, raise_severity, resolve,
                       schedule)

TODAY = date(2026, 12, 3)
PILOT, MECHANIC = 1, 2


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    db.init(c)
    c.execute("INSERT INTO aircraft (id, tail_number, model) VALUES (1, 'N1', 'A320')")
    c.executemany("INSERT INTO person (id, name, role) VALUES (?, ?, ?)",
                  [(PILOT, "Pilot", "pilot"), (MECHANIC, "Mech", "mechanic")])
    yield c
    c.close()


def events(conn, wid=None):
    sql = "SELECT at, actor_id, kind, from_value, to_value, note FROM writeup_event"
    rows = conn.execute(sql + (" WHERE writeup_id = ?" if wid else "") + " ORDER BY id",
                        (wid,) if wid else ()).fetchall()
    return [tuple(r) for r in rows]


def new(conn, severity="medium"):
    return create_writeup(conn, aircraft_id=1, title="t", description="", severity=severity,
                          form_token=uuid4().hex,
                          reported_by=PILOT, now="2026-12-03T09:00:00Z")


def test_full_history_is_recorded(conn):
    wid = new(conn)
    raise_severity(conn, wid, "high", actor_id=MECHANIC, now="2026-12-03T09:30:00Z")
    schedule(conn, wid, "2026-12-04", actor_id=PILOT, today=TODAY, now="2026-12-03T10:00:00Z")
    schedule(conn, wid, "2026-12-05", actor_id=MECHANIC, today=TODAY, seen_date="2026-12-04",
             now="2026-12-03T11:00:00Z")
    resolve(conn, wid, resolved_by=MECHANIC, notes="Replaced", now="2026-12-05T15:00:00Z")
    assert events(conn, wid) == [
        ("2026-12-03T09:00:00Z", PILOT, "reported", None, "medium", None),
        ("2026-12-03T09:30:00Z", MECHANIC, "severity_raised", "medium", "high", None),
        ("2026-12-03T10:00:00Z", PILOT, "scheduled", None, "2026-12-04", None),
        ("2026-12-03T11:00:00Z", MECHANIC, "rescheduled", "2026-12-04", "2026-12-05", None),
        ("2026-12-05T15:00:00Z", MECHANIC, "resolved", None, None, "Replaced"),
    ]


def test_event_time_matches_the_change(conn):
    wid = new(conn)
    schedule(conn, wid, "2026-12-04", actor_id=PILOT, today=TODAY)
    resolve(conn, wid, resolved_by=MECHANIC, notes="x")
    w = conn.execute("SELECT reported_at, resolved_at FROM writeup WHERE id = ?", (wid,)).fetchone()
    logged = events(conn, wid)
    assert logged[0][0] == w["reported_at"] and logged[-1][0] == w["resolved_at"]


@pytest.mark.parametrize("action, error", [
    (lambda c, wid: schedule(c, wid, "2026-12-04", actor_id=None, today=TODAY), ValidationError),
    (lambda c, wid: schedule(c, wid, "2026-12-04", actor_id=999, today=TODAY), ValidationError),
    (lambda c, wid: schedule(c, wid, "2026-12-01", actor_id=PILOT, today=TODAY), ValidationError),
    (lambda c, wid: raise_severity(c, wid, "high", actor_id=None), ValidationError),
    (lambda c, wid: raise_severity(c, wid, "low", actor_id=PILOT), ValidationError),
    (lambda c, wid: resolve(c, wid, resolved_by=MECHANIC, notes="x"), ConflictError),  # unscheduled
])
def test_rejected_actions_log_nothing(conn, action, error):
    wid = new(conn)
    before = events(conn)
    with pytest.raises(error):
        action(conn, wid)
    assert events(conn) == before


def test_change_and_event_are_one_transaction(conn):
    """If the event can't be written, the change is rolled back too."""
    wid = new(conn, "high")
    conn.execute("""CREATE TEMP TRIGGER fail_log BEFORE INSERT ON writeup_event
                    BEGIN SELECT RAISE(ABORT, 'log unavailable'); END""")
    with pytest.raises(sqlite3.IntegrityError):
        schedule(conn, wid, "2026-12-04", actor_id=PILOT, today=TODAY)
    with pytest.raises(sqlite3.IntegrityError):
        new(conn)
    row = conn.execute("SELECT status, scheduled_for FROM writeup WHERE id = ?", (wid,)).fetchone()
    assert tuple(row) == ("open", None)
    assert conn.execute("SELECT count(*) FROM writeup").fetchone()[0] == 1


@pytest.mark.parametrize("sql", [
    "UPDATE writeup_event SET actor_id = 2",
    "UPDATE writeup_event SET note = 'edited'",
    "DELETE FROM writeup_event",
])
def test_events_cannot_be_edited_or_deleted(conn, sql):
    new(conn)
    before = events(conn)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute(sql)
    assert events(conn) == before


def test_seed_history_matches_writeups(tmp_path):
    """Every demo write-up's current state is what its own history says."""
    c = db.connect(tmp_path / "s.db")
    db.init(c)
    seed.seed_if_empty(c, TODAY)
    for w in c.execute("SELECT * FROM writeup"):
        log = events(c, w["id"])
        assert log[0][2] == "reported" and log[0][1] == w["reported_by"]
        severity = log[0][4]
        scheduled_for = None
        for _, _, kind, _, to_value, _ in log:
            if kind == "severity_raised":
                severity = to_value
            elif kind in ("scheduled", "rescheduled"):
                scheduled_for = to_value
        assert severity == w["severity"] and scheduled_for == w["scheduled_for"]
        assert (log[-1][2] == "resolved") == (w["status"] == "resolved")
    c.close()


def test_timeline_on_writeup_page(tmp_path):
    path = tmp_path / "w.db"
    with db.session(path) as c:
        db.init(c)
        seed.seed_if_empty(c, TODAY)
    client = TestClient(web.create_app(path, today=lambda: TODAY))
    html = client.get("/writeups/5").text  # cracked window: reported medium, raised to high
    history = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.split("<h2>History</h2>")[1]))
    assert "Sam Okafor reported it as medium" in history
    assert "Priya Nair raised severity from medium to high" in history

    client.post("/writeups/5/schedule", data={"scheduled_for": "2026-12-04", "actor_id": "3"})
    html = client.get("/writeups/5").text
    assert "Lee Park" in html.split("<h2>History</h2>")[1] and "scheduled the repair for 2026-12-04" in html

    r = client.post("/writeups/5/schedule", data={"scheduled_for": "2026-12-05"})  # no name
    assert r.status_code == 422 and "Choose your name" in r.text
