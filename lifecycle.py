"""Write-up lifecycle: the only code that changes a write-up.

    open ──schedule──▶ scheduled ──resolve──▶ resolved
                        ↺ reschedule

Rules:
  * Resolving requires the repair to be scheduled first.
  * Severity can only be raised, and only while the write-up is active.
  * Only a mechanic can resolve a write-up; resolution notes are required.
  * Timestamps are set by the server in UTC, never by the user.

Every change records who did it in `writeup_event`, inside the same
transaction as the change: either both are saved or neither is.

Every update is guarded with `WHERE status = <expected>`, so a double-submitted
form or two people acting at once cannot both succeed: the loser gets a
ConflictError instead of silently overwriting.

Checks run in this order: write-up exists (404), its state allows the action
(409), then the form input is valid (422).

`now` and `today` can be passed in so tests and the demo data can replay
history; the web app never passes them.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timezone

SEVERITIES = ("low", "medium", "high")
SEVERITY_RANK = {s: i for i, s in enumerate(SEVERITIES)}


class LifecycleError(Exception):
    status_code = 400


class ValidationError(LifecycleError):
    status_code = 422


class ConflictError(LifecycleError):
    status_code = 409


class NotFoundError(LifecycleError):
    status_code = 404


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _get(conn: sqlite3.Connection, writeup_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM writeup WHERE id = ?", (writeup_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"Write-up #{writeup_id} does not exist.")
    return row


def _person(conn: sqlite3.Connection, person_id: int | None) -> sqlite3.Row | None:
    if person_id is None:
        return None
    return conn.execute("SELECT * FROM person WHERE id = ?", (person_id,)).fetchone()


def _require_actor(conn: sqlite3.Connection, actor_id: int | None) -> None:
    if _person(conn, actor_id) is None:
        raise ValidationError("Choose your name.")


def _log(conn, writeup_id, at, actor_id, kind, from_value=None, to_value=None, note=None):
    conn.execute(
        """INSERT INTO writeup_event (writeup_id, at, actor_id, kind, from_value, to_value, note)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (writeup_id, at, actor_id, kind, from_value, to_value, note))


def _change(conn: sqlite3.Connection, sql: str, params: tuple, event: tuple) -> None:
    """Apply a guarded UPDATE and log its event in one transaction."""
    with conn:
        if conn.execute(sql, params).rowcount != 1:
            raise ConflictError("Someone else changed this write-up first. Reload the page and try again.")
        _log(conn, *event)


def create_writeup(conn: sqlite3.Connection, *, aircraft_id: int | None, title: str,
                   description: str, severity: str, reported_by: int | None,
                   now: str | None = None) -> int:
    title, description = title.strip(), description.strip()
    if aircraft_id is None or conn.execute(
            "SELECT 1 FROM aircraft WHERE id = ?", (aircraft_id,)).fetchone() is None:
        raise ValidationError("Choose an aircraft.")
    if not title:
        raise ValidationError("A title is required.")
    # No default severity: guessing wrong could clear an aircraft that should be grounded.
    if severity not in SEVERITY_RANK:
        raise ValidationError("Choose a severity: high, medium or low.")
    if _person(conn, reported_by) is None:
        raise ValidationError("Choose who is reporting this.")
    now = now or utc_now()
    with conn:
        cur = conn.execute(
            """INSERT INTO writeup (aircraft_id, title, description, severity, status,
                                    reported_by, reported_at)
               VALUES (?, ?, ?, ?, 'open', ?, ?)""",
            (aircraft_id, title, description, severity, reported_by, now))
        _log(conn, cur.lastrowid, now, reported_by, "reported", to_value=severity)
    return cur.lastrowid


def schedule(conn: sqlite3.Connection, writeup_id: int, scheduled_for: str, *,
             actor_id: int | None, today: date, now: str | None = None) -> None:
    w = _get(conn, writeup_id)
    if w["status"] == "resolved":
        raise ConflictError("This write-up is already resolved, so it can't be rescheduled.")
    try:
        day = date.fromisoformat(scheduled_for.strip())
    except ValueError:
        raise ValidationError("Enter a valid repair date.") from None
    if day < today:
        raise ValidationError("The repair date can't be in the past.")
    _require_actor(conn, actor_id)
    kind = "rescheduled" if w["status"] == "scheduled" else "scheduled"
    _change(conn,
            """UPDATE writeup SET status = 'scheduled', scheduled_for = ?
               WHERE id = ? AND status = ? AND scheduled_for IS ?""",
            (day.isoformat(), writeup_id, w["status"], w["scheduled_for"]),
            (writeup_id, now or utc_now(), actor_id, kind, w["scheduled_for"], day.isoformat()))


def raise_severity(conn: sqlite3.Connection, writeup_id: int, new_severity: str, *,
                   actor_id: int | None, now: str | None = None) -> None:
    w = _get(conn, writeup_id)
    if w["status"] == "resolved":
        raise ConflictError("This write-up is already resolved, so its severity can't change.")
    if new_severity not in SEVERITY_RANK:
        raise ValidationError("Choose a severity: high, medium or low.")
    if SEVERITY_RANK[new_severity] <= SEVERITY_RANK[w["severity"]]:
        raise ValidationError(f"Severity can only be raised. It is currently {w['severity']}.")
    _require_actor(conn, actor_id)
    _change(conn,
            """UPDATE writeup SET severity = ?
               WHERE id = ? AND severity = ? AND status IN ('open', 'scheduled')""",
            (new_severity, writeup_id, w["severity"]),
            (writeup_id, now or utc_now(), actor_id, "severity_raised", w["severity"], new_severity))


def resolve(conn: sqlite3.Connection, writeup_id: int, *, resolved_by: int | None,
            notes: str, now: str | None = None) -> None:
    w = _get(conn, writeup_id)
    if w["status"] == "resolved":
        raise ConflictError("This write-up is already resolved.")
    if w["status"] == "open":
        raise ConflictError("Schedule the repair before resolving it.")
    person = _person(conn, resolved_by)
    if person is None or person["role"] != "mechanic":
        raise ValidationError("Choose the mechanic who signed off the repair.")
    notes = notes.strip()
    if not notes:
        raise ValidationError("Describe what was done to fix it.")
    now = now or utc_now()
    _change(conn,
            """UPDATE writeup SET status = 'resolved', resolved_by = ?, resolved_at = ?,
                                  resolution_notes = ?
               WHERE id = ? AND status = 'scheduled'""",
            (resolved_by, now, notes, writeup_id),
            (writeup_id, now, resolved_by, "resolved", None, None, notes))
