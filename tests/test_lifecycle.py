"""Write-up lifecycle, and how each step changes clearance."""

import sqlite3
from uuid import uuid4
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
    return create_writeup(conn, aircraft_id=aircraft_id, title="Cracked window", form_token=uuid4().hex,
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
    schedule(conn, wid, "2026-12-04", actor_id=MECHANIC, today=TODAY)
    assert grounded(conn), "scheduling must not clear the aircraft"
    resolve(conn, wid, resolved_by=MECHANIC, notes="Replaced window")
    assert not grounded(conn)


def test_grounding_one_aircraft_leaves_others_cleared(conn):
    new(conn, "high", AIRCRAFT)
    assert grounded(conn, AIRCRAFT) and not grounded(conn, OTHER_AIRCRAFT)


def test_aircraft_stays_grounded_until_every_high_is_resolved(conn):
    a, b = new(conn), new(conn)
    for wid in (a, b):
        schedule(conn, wid, "2026-12-03", actor_id=MECHANIC, today=TODAY)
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
    args = dict(aircraft_id=AIRCRAFT, title="t", description="", severity="high", reported_by=PILOT,
                form_token="tok")
    args.update(kwargs)
    with pytest.raises(ValidationError, match=message):
        create_writeup(conn, **args)
    assert conn.execute("SELECT count(*) FROM writeup").fetchone()[0] == 0


# --- schedule -------------------------------------------------------------

def test_schedule_rejects_past_and_bad_dates(conn):
    wid = new(conn)
    with pytest.raises(ValidationError, match="past"):
        schedule(conn, wid, "2026-12-02", actor_id=MECHANIC, today=TODAY)
    with pytest.raises(ValidationError, match="valid"):
        schedule(conn, wid, "next tuesday", actor_id=MECHANIC, today=TODAY)
    assert status(conn, wid) == "open"


def test_reschedule(conn):
    wid = new(conn)
    schedule(conn, wid, "2026-12-03", actor_id=MECHANIC, today=TODAY)
    schedule(conn, wid, "2026-12-10", actor_id=MECHANIC, today=TODAY, seen_date="2026-12-03")
    row = conn.execute("SELECT status, scheduled_for FROM writeup WHERE id = ?", (wid,)).fetchone()
    assert tuple(row) == ("scheduled", "2026-12-10")


def test_cannot_schedule_resolved(conn):
    wid = new(conn)
    schedule(conn, wid, "2026-12-03", actor_id=MECHANIC, today=TODAY)
    resolve(conn, wid, resolved_by=MECHANIC, notes="fixed")
    with pytest.raises(ConflictError):
        schedule(conn, wid, "2026-12-10", actor_id=MECHANIC, today=TODAY)


# --- severity -------------------------------------------------------------

def test_raising_medium_to_high_grounds_immediately(conn):
    wid = new(conn, "medium")
    assert not grounded(conn)
    raise_severity(conn, wid, "high", actor_id=MECHANIC)
    assert grounded(conn)


@pytest.mark.parametrize("current, requested", [("high", "medium"), ("high", "low"),
                                                ("medium", "medium"), ("medium", "low")])
def test_severity_cannot_go_down_or_stay(conn, current, requested):
    wid = new(conn, current)
    with pytest.raises(ValidationError, match="only be raised"):
        raise_severity(conn, wid, requested, actor_id=MECHANIC)


def test_resolved_severity_is_frozen(conn):
    wid = new(conn, "low")
    schedule(conn, wid, "2026-12-03", actor_id=MECHANIC, today=TODAY)
    resolve(conn, wid, resolved_by=MECHANIC, notes="fixed")
    with pytest.raises(ConflictError):
        raise_severity(conn, wid, "high", actor_id=MECHANIC)


# --- resolve --------------------------------------------------------------

def test_cannot_resolve_unscheduled(conn):
    wid = new(conn)
    with pytest.raises(ConflictError, match="Schedule"):
        resolve(conn, wid, resolved_by=MECHANIC, notes="fixed")
    assert grounded(conn)


def test_resolve_twice_is_a_conflict(conn):
    wid = new(conn)
    schedule(conn, wid, "2026-12-03", actor_id=MECHANIC, today=TODAY)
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
    schedule(conn, wid, "2026-12-03", actor_id=MECHANIC, today=TODAY)
    with pytest.raises(ValidationError, match=message):
        resolve(conn, wid, resolved_by=resolved_by, notes=notes)
    assert grounded(conn)


def test_unknown_writeup(conn):
    for action in (lambda: schedule(conn, 42, "2026-12-03", actor_id=MECHANIC, today=TODAY),
                   lambda: raise_severity(conn, 42, "high", actor_id=MECHANIC),
                   lambda: resolve(conn, 42, resolved_by=MECHANIC, notes="x")):
        with pytest.raises(NotFoundError):
            action()


@pytest.mark.parametrize("action", [
    lambda c, wid: raise_severity(c, wid, "high", actor_id=MECHANIC),
    lambda c, wid: schedule(c, wid, "2026-12-09", actor_id=MECHANIC, today=TODAY, seen_date="2026-12-04"),
    lambda c, wid: resolve(c, wid, resolved_by=MECHANIC, notes="fixed"),
])
def test_stale_update_is_a_conflict_and_logs_nothing(conn, monkeypatch, action):
    """Two people act at once: the row changes between our read and our write."""
    import lifecycle
    wid = new(conn, "medium")
    schedule(conn, wid, "2026-12-04", actor_id=MECHANIC, today=TODAY)
    stale = lifecycle._get(conn, wid)
    action(conn, wid)  # the other person gets there first
    events = conn.execute("SELECT count(*) FROM writeup_event").fetchone()[0]

    monkeypatch.setattr(lifecycle, "_get", lambda c, i: stale)  # we still see the old row
    with pytest.raises(ConflictError, match="Someone else"):
        action(conn, wid)
    assert conn.execute("SELECT count(*) FROM writeup_event").fetchone()[0] == events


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
