"""Write-up lifecycle, and how each step changes clearance."""

import sqlite3
from datetime import date

import pytest

import clearance
import db
from lifecycle import (ConflictError, NotFoundError, ValidationError, create_writeup,
                       raise_severity, resolve, schedule)

TODAY = date(2026, 12, 3)
AIRCRAFT, OTHER_AIRCRAFT, PILOT, MECHANIC = 1, 2, 1, 2


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    db.init(c)
    c.executemany("INSERT INTO aircraft (id, tail_number, model) VALUES (?, ?, 'A320')",
                  [(AIRCRAFT, "N1"), (OTHER_AIRCRAFT, "N2")])
    c.executemany("INSERT INTO person (id, name, role) VALUES (?, ?, ?)",
                  [(PILOT, "Pilot", "pilot"), (MECHANIC, "Mech", "mechanic")])
    yield c
    c.close()


def new(conn, severity="high", aircraft_id=AIRCRAFT):
    return create_writeup(conn, aircraft_id=aircraft_id, title="Cracked window",
                          description="", severity=severity, reported_by=PILOT)


def grounded(conn, aircraft_id=AIRCRAFT):
    return clearance.aircraft_status(conn, aircraft_id, TODAY).grounded


def status(conn, wid):
    return conn.execute("SELECT status FROM writeup WHERE id = ?", (wid,)).fetchone()[0]


# --- full journey ---------------------------------------------------------

def test_high_writeup_grounds_until_resolved(conn):
    assert not grounded(conn)
    wid = new(conn, "high")
    assert grounded(conn)
    schedule(conn, wid, "2026-12-04", today=TODAY)
    assert grounded(conn), "scheduling must not clear the aircraft"
    resolve(conn, wid, resolved_by=MECHANIC, notes="Replaced window")
    assert not grounded(conn)


def test_grounding_one_aircraft_leaves_others_cleared(conn):
    new(conn, "high", AIRCRAFT)
    assert grounded(conn, AIRCRAFT) and not grounded(conn, OTHER_AIRCRAFT)


def test_aircraft_stays_grounded_until_every_high_is_resolved(conn):
    a, b = new(conn), new(conn)
    for wid in (a, b):
        schedule(conn, wid, "2026-12-03", today=TODAY)
    resolve(conn, a, resolved_by=MECHANIC, notes="fixed")
    assert grounded(conn)
    resolve(conn, b, resolved_by=MECHANIC, notes="fixed")
    assert not grounded(conn)


# --- create ---------------------------------------------------------------

@pytest.mark.parametrize("kwargs, message", [
    ({"severity": ""}, "severity"),
    ({"severity": "critical"}, "severity"),
    ({"title": "   "}, "title"),
    ({"aircraft_id": 999}, "aircraft"),
    ({"aircraft_id": None}, "aircraft"),
    ({"reported_by": 999}, "reporting"),
])
def test_create_rejects_bad_input_and_stores_nothing(conn, kwargs, message):
    args = dict(aircraft_id=AIRCRAFT, title="t", description="", severity="high", reported_by=PILOT)
    args.update(kwargs)
    with pytest.raises(ValidationError, match=message):
        create_writeup(conn, **args)
    assert conn.execute("SELECT count(*) FROM writeup").fetchone()[0] == 0


# --- schedule -------------------------------------------------------------

def test_schedule_rejects_past_and_bad_dates(conn):
    wid = new(conn)
    with pytest.raises(ValidationError, match="past"):
        schedule(conn, wid, "2026-12-02", today=TODAY)
    with pytest.raises(ValidationError, match="valid"):
        schedule(conn, wid, "next tuesday", today=TODAY)
    assert status(conn, wid) == "open"


def test_reschedule(conn):
    wid = new(conn)
    schedule(conn, wid, "2026-12-03", today=TODAY)
    schedule(conn, wid, "2026-12-10", today=TODAY)
    row = conn.execute("SELECT status, scheduled_for FROM writeup WHERE id = ?", (wid,)).fetchone()
    assert tuple(row) == ("scheduled", "2026-12-10")


def test_cannot_schedule_resolved(conn):
    wid = new(conn)
    schedule(conn, wid, "2026-12-03", today=TODAY)
    resolve(conn, wid, resolved_by=MECHANIC, notes="fixed")
    with pytest.raises(ConflictError):
        schedule(conn, wid, "2026-12-10", today=TODAY)


# --- severity -------------------------------------------------------------

def test_raising_medium_to_high_grounds_immediately(conn):
    wid = new(conn, "medium")
    assert not grounded(conn)
    raise_severity(conn, wid, "high")
    assert grounded(conn)


@pytest.mark.parametrize("current, requested", [("high", "medium"), ("high", "low"),
                                                ("medium", "medium"), ("medium", "low")])
def test_severity_cannot_go_down_or_stay(conn, current, requested):
    wid = new(conn, current)
    with pytest.raises(ValidationError, match="only be raised"):
        raise_severity(conn, wid, requested)


def test_resolved_severity_is_frozen(conn):
    wid = new(conn, "low")
    schedule(conn, wid, "2026-12-03", today=TODAY)
    resolve(conn, wid, resolved_by=MECHANIC, notes="fixed")
    with pytest.raises(ConflictError):
        raise_severity(conn, wid, "high")


# --- resolve --------------------------------------------------------------

def test_cannot_resolve_unscheduled(conn):
    wid = new(conn)
    with pytest.raises(ConflictError, match="Schedule"):
        resolve(conn, wid, resolved_by=MECHANIC, notes="fixed")
    assert grounded(conn)


def test_resolve_twice_is_a_conflict(conn):
    wid = new(conn)
    schedule(conn, wid, "2026-12-03", today=TODAY)
    resolve(conn, wid, resolved_by=MECHANIC, notes="fixed")
    with pytest.raises(ConflictError, match="already"):
        resolve(conn, wid, resolved_by=MECHANIC, notes="fixed again")


@pytest.mark.parametrize("resolved_by, notes, message", [
    (PILOT, "fixed", "mechanic"),
    (None, "fixed", "mechanic"),
    (MECHANIC, "   ", "Describe"),
])
def test_resolve_requires_mechanic_and_notes(conn, resolved_by, notes, message):
    wid = new(conn)
    schedule(conn, wid, "2026-12-03", today=TODAY)
    with pytest.raises(ValidationError, match=message):
        resolve(conn, wid, resolved_by=resolved_by, notes=notes)
    assert grounded(conn)


def test_unknown_writeup(conn):
    for action in (lambda: schedule(conn, 42, "2026-12-03", today=TODAY),
                   lambda: raise_severity(conn, 42, "high"),
                   lambda: resolve(conn, 42, resolved_by=MECHANIC, notes="x")):
        with pytest.raises(NotFoundError):
            action()


def test_stale_update_is_a_conflict(conn):
    """Simulates two people acting at once: the row changed between read and write."""
    wid = new(conn, "medium")
    from lifecycle import _update
    raise_severity(conn, wid, "high")  # someone else got there first
    with pytest.raises(ConflictError, match="Someone else"):
        _update(conn, "UPDATE writeup SET severity = 'high' WHERE id = ? AND severity = 'medium'", (wid,))


# --- database constraints (defence in depth) ------------------------------

@pytest.mark.parametrize("sql", [
    "UPDATE writeup SET status = 'resolved'",                        # no sign-off
    "UPDATE writeup SET status = 'scheduled'",                       # no date
    "UPDATE writeup SET severity = 'critical'",
    "UPDATE writeup SET resolved_at = '2026-12-03T00:00:00Z', resolved_by = 2, "
    "resolution_notes = 'x', status = 'resolved'",                   # resolved without scheduling
])
def test_database_rejects_inconsistent_rows(conn, sql):
    new(conn)
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(sql)
