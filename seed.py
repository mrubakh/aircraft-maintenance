"""Demo data, loaded only when the database is empty.

Each aircraft shows a different clearance case on the fleet board. The history
is replayed through lifecycle.py, the same code the app uses, so every
write-up and its timeline are consistent. Dates are relative to today so the
demo always looks current.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, time, timedelta, timezone

import lifecycle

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

# Each story: (aircraft, title, description, severity, reporter, (days ago, UTC hour)), steps.
# Steps: ("schedule", who, when, repair date as days from today)
#        ("raise",    who, when, new severity)
#        ("resolve",  who, when, notes)
STORIES = [
    # N101TG: a high-severity issue that was fixed last week -> CLEARED
    ((1, "Engine 1 oil pressure fluctuating", "Needle oscillating ±10 psi in cruise.",
      "high", DANA, (7, 9)),
     [("schedule", LEE, (7, 11), -6),
      ("resolve", LEE, (6, 17), "Replaced oil pressure transducer. Ground run normal.")]),

    # N102TG: only medium/low issues, one overdue, one unscheduled -> CLEARED with warnings
    ((2, "Cabin PA inaudible in rows 20–25", "Announcements very faint at the back.",
      "medium", SAM, (1, 9)), []),
    ((2, "Lavatory 2 soap dispenser broken", "", "low", DANA, (5, 9)),
     [("schedule", PRIYA, (5, 11), -2)]),
    ((2, "Seat 14C tray table latch loose", "", "low", SAM, (2, 9)),
     [("schedule", PRIYA, (2, 11), 3)]),

    # N103TG: reported as medium, raised to high on inspection, not scheduled -> GROUNDED
    ((3, "Cracked first officer side window", "Crack ~4 in. at lower aft corner.",
      "medium", SAM, (1, 20)),
     [("raise", PRIYA, (1, 21), "high")]),

    # N104TG: high issue scheduled, then moved to tomorrow -> still GROUNDED
    ((4, "Hydraulic system B low-pressure light flickering",
      "Intermittent on taxi-in, no fluid loss observed.", "high", DANA, (1, 9)),
     [("schedule", LEE, (1, 11), 0),
      ("schedule", LEE, (1, 15), 1)]),
    ((4, "Galley oven 1 not heating", "", "medium", SAM, (10, 9)),
     [("schedule", PRIYA, (10, 11), -9),
      ("resolve", PRIYA, (9, 17), "Replaced heating element and tested.")]),

    # N105TG: two high issues, one fixed, one not -> still GROUNDED
    ((5, "Bird strike, left wing leading edge", "Dent ~2 in. near slat 2.",
      "high", DANA, (3, 9)),
     [("schedule", TOMAS, (3, 11), -2),
      ("resolve", TOMAS, (2, 17), "Inspected per SRM, dent within limits, blended and painted.")]),
    ((5, "Left main gear tire worn to limits", "Tread at wear indicator on #2 tire.",
      "high", SAM, (1, 9)),
     [("schedule", TOMAS, (1, 11), 0)]),
    ((5, "Reading light 8A inoperative", "", "low", SAM, (1, 9)), []),
]


def _at(today: date, when: tuple[int, int]) -> str:
    days_ago, hour = when
    dt = datetime.combine(today - timedelta(days=days_ago), time(hour), tzinfo=timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def seed_if_empty(conn: sqlite3.Connection, today: date) -> bool:
    if conn.execute("SELECT 1 FROM aircraft LIMIT 1").fetchone():
        return False
    with conn:
        conn.executemany("INSERT INTO person (id, name, role) VALUES (?, ?, ?)", PEOPLE)
        conn.executemany("INSERT INTO aircraft (id, tail_number, model) VALUES (?, ?, ?)", AIRCRAFT)
    for n, ((aircraft_id, title, description, severity, reporter, when), steps) in enumerate(STORIES):
        wid = lifecycle.create_writeup(conn, aircraft_id=aircraft_id, title=title,
                                       description=description, severity=severity,
                                       reported_by=reporter, form_token=f"seed-{n}",
                                       now=_at(today, when))
        seen = None
        for action, who, when, value in steps:
            now = _at(today, when)
            if action == "schedule":
                repair_day = (today + timedelta(days=value)).isoformat()
                lifecycle.schedule(conn, wid, repair_day, actor_id=who, now=now, seen_date=seen,
                                   today=today - timedelta(days=when[0]))
                seen = repair_day
            elif action == "raise":
                lifecycle.raise_severity(conn, wid, value, actor_id=who, now=now)
            else:
                lifecycle.resolve(conn, wid, resolved_by=who, notes=value, now=now)
    return True
