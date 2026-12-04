"""Demo data, loaded only when the database is empty.

Each aircraft shows a different clearance case on the fleet board.
Dates are relative to today so the demo always looks current.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, time, timedelta, timezone

PEOPLE = [
    (1, "Dana Reyes", "pilot"),
    (2, "Sam Okafor", "pilot"),
    (3, "Lee Park", "mechanic"),
    (4, "Priya Nair", "mechanic"),
    (5, "Tomás Silva", "mechanic"),
]

AIRCRAFT = [
    (1, "N101TG", "Airbus A320neo"),
    (2, "N102TG", "Boeing 737-800"),
    (3, "N103TG", "Embraer E175"),
    (4, "N104TG", "Airbus A321"),
    (5, "N105TG", "Boeing 737 MAX 8"),
]

DANA, SAM, LEE, PRIYA, TOMAS = 1, 2, 3, 4, 5

# (aircraft, title, description, severity, reporter, reported days ago,
#  scheduled in N days (None = unscheduled), resolution (mechanic, days ago, notes) or None)
WRITEUPS = [
    # N101TG: a high-severity issue that was fixed last week -> CLEARED
    (1, "Engine 1 oil pressure fluctuating", "Needle oscillating ±10 psi in cruise.",
     "high", DANA, 7, -6, (LEE, 6, "Replaced oil pressure transducer. Ground run normal.")),

    # N102TG: only medium/low issues, one overdue -> CLEARED with warnings
    (2, "Cabin PA inaudible in rows 20–25", "Announcements very faint at the back.",
     "medium", SAM, 1, None, None),
    (2, "Lavatory 2 soap dispenser broken", "", "low", DANA, 5, -2, None),
    (2, "Seat 14C tray table latch loose", "", "low", SAM, 2, 3, None),

    # N103TG: high issue just reported, not yet scheduled -> GROUNDED
    (3, "Cracked first officer side window", "Crack ~4 in. at lower aft corner, outer pane.",
     "high", SAM, 0, None, None),

    # N104TG: high issue scheduled for tomorrow -> still GROUNDED
    (4, "Hydraulic system B low-pressure light flickering",
     "Intermittent on taxi-in, no fluid loss observed.", "high", DANA, 1, 1, None),
    (4, "Galley oven 1 not heating", "", "medium", SAM, 10, -9,
     (PRIYA, 9, "Replaced heating element and tested.")),

    # N105TG: two high issues, one fixed, one not -> still GROUNDED
    (5, "Bird strike, left wing leading edge", "Dent ~2 in. near slat 2.",
     "high", DANA, 3, -2, (TOMAS, 2, "Inspected per SRM, dent within limits, blended and painted.")),
    (5, "Left main gear tire worn to limits", "Tread at wear indicator on #2 tire.",
     "high", SAM, 1, 0, None),
    (5, "Reading light 8A inoperative", "", "low", SAM, 1, None, None),
]


def _at(today: date, days_ago: int, hour: int) -> str:
    dt = datetime.combine(today - timedelta(days=days_ago), time(hour), tzinfo=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def seed_if_empty(conn: sqlite3.Connection, today: date) -> bool:
    if conn.execute("SELECT 1 FROM aircraft LIMIT 1").fetchone():
        return False
    with conn:
        conn.executemany("INSERT INTO person (id, name, role) VALUES (?, ?, ?)", PEOPLE)
        conn.executemany("INSERT INTO aircraft (id, tail_number, model) VALUES (?, ?, ?)", AIRCRAFT)
        for (aircraft_id, title, description, severity, reporter, reported_ago,
             scheduled_in, resolution) in WRITEUPS:
            scheduled_for = None if scheduled_in is None else (today + timedelta(days=scheduled_in)).isoformat()
            status = "resolved" if resolution else ("scheduled" if scheduled_for else "open")
            resolved_by, resolved_at, notes = (
                (resolution[0], _at(today, resolution[1], 17), resolution[2]) if resolution
                else (None, None, None))
            conn.execute(
                """INSERT INTO writeup (aircraft_id, title, description, severity, status,
                       reported_by, reported_at, scheduled_for, resolved_by, resolved_at,
                       resolution_notes)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (aircraft_id, title, description, severity, status, reporter,
                 _at(today, reported_ago, 9), scheduled_for, resolved_by, resolved_at, notes))
    return True
