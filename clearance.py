"""The single source of truth for whether an aircraft may fly.

Rule: an aircraft is GROUNDED if at least one of its write-ups is high
severity and not yet resolved. Otherwise it is CLEARED.

Scheduling a repair does not clear an aircraft; only resolving it does.
Clearance is computed on every read and never stored, so it cannot go stale.
Every page asks this module; nothing else decides clearance.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from typing import Any, Mapping, Sequence

GROUNDING_SEVERITY = "high"
ACTIVE_STATUSES = frozenset({"open", "scheduled"})

Writeup = Mapping[str, Any]


def is_active(w: Writeup) -> bool:
    return w["status"] in ACTIVE_STATUSES


def blocking_writeups(writeups: Sequence[Writeup]) -> list[Writeup]:
    """The write-ups that keep an aircraft on the ground."""
    return [w for w in writeups if is_active(w) and w["severity"] == GROUNDING_SEVERITY]


def is_grounded(writeups: Sequence[Writeup]) -> bool:
    return bool(blocking_writeups(writeups))


def is_overdue(w: Writeup, today: date) -> bool:
    """Scheduled repair date has passed and it is still not resolved.

    Overdue is a warning only; it never grounds an aircraft by itself.
    """
    return w["status"] == "scheduled" and date.fromisoformat(w["scheduled_for"]) < today


@dataclass
class AircraftStatus:
    aircraft: Mapping[str, Any]
    active: list[Writeup]
    blocking: list[Writeup]
    overdue: list[Writeup]
    unscheduled: list[Writeup]

    @property
    def grounded(self) -> bool:
        return bool(self.blocking)

    def count(self, severity: str) -> int:
        return sum(1 for w in self.active if w["severity"] == severity)


def status_for(aircraft: Mapping[str, Any], writeups: Sequence[Writeup], today: date) -> AircraftStatus:
    active = [w for w in writeups if is_active(w)]
    return AircraftStatus(
        aircraft=aircraft,
        active=active,
        blocking=blocking_writeups(writeups),
        overdue=[w for w in active if is_overdue(w, today)],
        unscheduled=[w for w in active if w["status"] == "open"],
    )


_WRITEUPS_SQL = """
    SELECT * FROM writeup
    WHERE status IN ({})
""".format(", ".join(f"'{s}'" for s in sorted(ACTIVE_STATUSES)))


def fleet_status(conn: sqlite3.Connection, today: date) -> list[AircraftStatus]:
    """Every aircraft, grounded ones first, then by tail number."""
    by_aircraft: dict[int, list[Writeup]] = defaultdict(list)
    for w in conn.execute(_WRITEUPS_SQL + " ORDER BY id"):
        by_aircraft[w["aircraft_id"]].append(w)
    statuses = [
        status_for(a, by_aircraft[a["id"]], today)
        for a in conn.execute("SELECT * FROM aircraft")
    ]
    statuses.sort(key=lambda s: (not s.grounded, s.aircraft["tail_number"]))
    return statuses


def aircraft_status(conn: sqlite3.Connection, aircraft_id: int, today: date) -> AircraftStatus | None:
    aircraft = conn.execute("SELECT * FROM aircraft WHERE id = ?", (aircraft_id,)).fetchone()
    if aircraft is None:
        return None
    writeups = conn.execute(
        _WRITEUPS_SQL + " AND aircraft_id = ? ORDER BY id", (aircraft_id,)
    ).fetchall()
    return status_for(aircraft, writeups, today)
