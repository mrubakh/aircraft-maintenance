"""Clearance rules. These are the cases that must never be wrong."""

from datetime import date

import pytest

import clearance
import db

TODAY = date(2026, 12, 3)


def wu(severity, status="open", scheduled_for=None, aircraft_id=1):
    if status != "open" and scheduled_for is None:
        scheduled_for = "2026-12-04"
    return {"severity": severity, "status": status,
            "scheduled_for": scheduled_for, "aircraft_id": aircraft_id}


CASES = [
    ("no write-ups", [], False),
    ("only low and medium open", [wu("low"), wu("medium"), wu("medium", "scheduled")], False),
    ("high open and unscheduled", [wu("high")], True),
    ("high scheduled (scheduling is not fixing)", [wu("high", "scheduled")], True),
    ("high resolved", [wu("high", "resolved")], False),
    ("two highs, one resolved", [wu("high", "resolved"), wu("high", "scheduled")], True),
    ("two highs, both resolved", [wu("high", "resolved"), wu("high", "resolved")], False),
    ("medium overdue does not ground", [wu("medium", "scheduled", "2026-11-01")], False),
    ("high among many lower", [wu("low"), wu("medium"), wu("high"), wu("low", "resolved")], True),
]


@pytest.mark.parametrize("name, writeups, grounded", CASES, ids=[c[0] for c in CASES])
def test_grounding(name, writeups, grounded):
    assert clearance.is_grounded(writeups) is grounded


def test_blocking_lists_only_active_highs():
    a, b = wu("high"), wu("high", "scheduled")
    writeups = [a, wu("medium"), wu("high", "resolved"), b]
    assert clearance.blocking_writeups(writeups) == [a, b]


@pytest.mark.parametrize("w, overdue", [
    (wu("low", "scheduled", "2026-12-02"), True),
    (wu("low", "scheduled", "2026-12-03"), False),  # due today is not overdue
    (wu("low", "scheduled", "2026-12-04"), False),
    (wu("low", "open"), False),                     # unscheduled is flagged separately
    (wu("low", "resolved", "2026-11-01"), False),
])
def test_overdue(w, overdue):
    assert clearance.is_overdue(w, TODAY) is overdue


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    db.init(c)
    c.executemany("INSERT INTO aircraft (id, tail_number, model) VALUES (?, ?, ?)",
                  [(1, "N2", "A320"), (2, "N1", "B737"), (3, "N3", "E175")])
    c.execute("INSERT INTO person (id, name, role) VALUES (1, 'P', 'pilot')")
    yield c
    c.close()


def insert(conn, aircraft_id, severity, status="open", scheduled_for=None):
    resolved = status == "resolved"
    conn.execute(
        """INSERT INTO writeup (aircraft_id, title, severity, status, reported_by, reported_at,
                                scheduled_for, resolved_by, resolved_at, resolution_notes)
           VALUES (?, 't', ?, ?, 1, '2026-12-01T00:00:00Z', ?, ?, ?, ?)""",
        (aircraft_id, severity, status, scheduled_for,
         1 if resolved else None, "2026-12-02T00:00:00Z" if resolved else None,
         "fixed" if resolved else None))


def test_fleet_status_isolates_aircraft_and_sorts_grounded_first(conn):
    insert(conn, 3, "high")
    insert(conn, 1, "high", "resolved", "2026-12-02")
    insert(conn, 1, "low", "scheduled", "2026-12-01")
    fleet = clearance.fleet_status(conn, TODAY)
    assert [(s.aircraft["tail_number"], s.grounded) for s in fleet] == [
        ("N3", True), ("N1", False), ("N2", False)]
    n2 = fleet[2]
    assert len(n2.active) == 1 and len(n2.overdue) == 1 and n2.blocking == []


def test_aircraft_status_unknown_aircraft(conn):
    assert clearance.aircraft_status(conn, 999, TODAY) is None
