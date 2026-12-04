"""Random sequences of report / schedule / raise / resolve, checked after every step.

Hypothesis drives the real lifecycle functions with valid and invalid actions
(bad ids, wrong people, past dates, stale pages, double submits, time passing).
A small model, written independently of the app, predicts each outcome. After
every step we check that:

  * the action succeeded or failed exactly as the model predicted
  * every aircraft's clearance matches the brief's rule applied to the model
  * every write-up row in the database matches the model
  * replaying each write-up's history rebuilds that row exactly
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

import clearance
import db
import lifecycle
from lifecycle import ConflictError, NotFoundError, ValidationError

AIRCRAFT = [1, 2, 3]
PILOT, MECHANIC_A, MECHANIC_B = 1, 2, 3
PEOPLE = {PILOT: "pilot", MECHANIC_A: "mechanic", MECHANIC_B: "mechanic"}
RANK = {"low": 0, "medium": 1, "high": 2}

people = st.sampled_from([PILOT, MECHANIC_A, MECHANIC_B, 99, None])  # 99 / None: nobody
severities = st.sampled_from(["low", "medium", "high", "critical", ""])


@dataclass
class Expected:
    aircraft_id: int
    severity: str
    status: str = "open"
    scheduled_for: str | None = None
    token: str = ""


class MaintenanceMachine(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.conn = db.connect(":memory:")
        db.init(self.conn)
        self.conn.executemany("INSERT INTO aircraft (id, tail_number, model) VALUES (?, ?, 'A320')",
                              [(a, f"N{a}") for a in AIRCRAFT])
        self.conn.executemany("INSERT INTO person (id, name, role) VALUES (?, ?, ?)",
                              [(i, f"P{i}", r) for i, r in PEOPLE.items()])
        self.model: dict[int, Expected] = {}
        self.today = date(2026, 12, 3)
        self.minute = 0

    def teardown(self):
        self.conn.close()

    # --- helpers ----------------------------------------------------------

    def now(self) -> str:
        self.minute += 1
        start = datetime.combine(self.today, datetime.min.time(), tzinfo=timezone.utc)
        return (start + timedelta(hours=12, minutes=self.minute)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def pick(self, data, *, include_missing=True) -> int:
        choices = sorted(self.model) + ([0, max(self.model, default=0) + 1] if include_missing else [])
        return data.draw(st.sampled_from(choices or [1]))

    def expect(self, error, action):
        """Run the action; it must raise exactly `error` (or nothing if None)."""
        try:
            result = action()
        except (NotFoundError, ConflictError, ValidationError) as e:
            assert type(e) is error, f"expected {error and error.__name__}, got {type(e).__name__}: {e}"
            return None
        assert error is None, f"expected {error.__name__}, but it succeeded"
        return result

    # --- rules ------------------------------------------------------------

    @rule(data=st.data(), aircraft=st.sampled_from(AIRCRAFT + [0, 42]), severity=severities,
          reporter=people, title=st.sampled_from(["Cracked window", "  ", ""]),
          reuse_token=st.booleans())
    def report(self, data, aircraft, severity, reporter, title, reuse_token):
        tokens = [m.token for m in self.model.values()]
        if reuse_token and tokens:
            token = data.draw(st.sampled_from(tokens))  # double submit of an earlier form
        else:
            token = data.draw(st.sampled_from([f"form-{len(self.model)}-{self.minute}", "", "  "]))

        existing = next((wid for wid, m in self.model.items() if m.token == token.strip()), None)
        if not token.strip():
            error = ValidationError
        elif existing is not None:
            error = None
        elif aircraft not in AIRCRAFT or not title.strip() or severity not in RANK or reporter not in PEOPLE:
            error = ValidationError
        else:
            error = None

        wid = self.expect(error, lambda: lifecycle.create_writeup(
            self.conn, aircraft_id=aircraft, title=title, description="", severity=severity,
            reported_by=reporter, form_token=token, now=self.now()))
        if existing is not None:
            assert wid == existing, "a repeated form must return the original write-up"
        elif error is None:
            assert wid not in self.model
            self.model[wid] = Expected(aircraft, severity, token=token.strip())

    @rule(data=st.data(), days=st.integers(-2, 6), actor=people, stale=st.booleans())
    def schedule(self, data, days, actor, stale):
        wid = self.pick(data)
        day = (self.today + timedelta(days=days)).isoformat()
        m = self.model.get(wid)
        current = m.scheduled_for if m else None
        seen = (data.draw(st.sampled_from([None, (self.today + timedelta(days=9)).isoformat()]))
                if stale else current)

        if m is None:
            error = NotFoundError
        elif m.status == "resolved":
            error = ConflictError
        elif days < 0 or actor not in PEOPLE:
            error = ValidationError
        elif day == current:
            error = None  # same date again: no change
        elif seen != current:
            error = ConflictError
        else:
            error = None

        self.expect(error, lambda: lifecycle.schedule(
            self.conn, wid, day, actor_id=actor, today=self.today, seen_date=seen, now=self.now()))
        if error is None:
            m.status, m.scheduled_for = "scheduled", day
        self.last_schedule = (wid, day, actor, seen)

    @rule()
    def resubmit_last_schedule(self):
        """The same schedule form submitted again (double click or refresh)."""
        if not getattr(self, "last_schedule", None):
            return
        wid, day, actor, seen = self.last_schedule
        m = self.model.get(wid)
        if m is None:
            error = NotFoundError
        elif m.status == "resolved":
            error = ConflictError
        elif date.fromisoformat(day) < self.today or actor not in PEOPLE:
            error = ValidationError
        elif day == m.scheduled_for:
            error = None  # already that date: no change, no event
        elif seen != m.scheduled_for:
            error = ConflictError
        else:
            error = None
        self.expect(error, lambda: lifecycle.schedule(
            self.conn, wid, day, actor_id=actor, today=self.today, seen_date=seen, now=self.now()))
        if error is None:
            m.status, m.scheduled_for = "scheduled", day

    @rule(data=st.data(), severity=severities, actor=people)
    def raise_severity(self, data, severity, actor):
        wid = self.pick(data)
        m = self.model.get(wid)
        if m is None:
            error = NotFoundError
        elif m.status == "resolved":
            error = ConflictError
        elif severity not in RANK or RANK[severity] <= RANK[m.severity] or actor not in PEOPLE:
            error = ValidationError
        else:
            error = None
        self.expect(error, lambda: lifecycle.raise_severity(
            self.conn, wid, severity, actor_id=actor, now=self.now()))
        if error is None:
            m.severity = severity

    @rule(data=st.data(), by=people, notes=st.sampled_from(["Replaced part", "   ", ""]))
    def resolve(self, data, by, notes):
        wid = self.pick(data)
        m = self.model.get(wid)
        if m is None:
            error = NotFoundError
        elif m.status in ("resolved", "open"):
            error = ConflictError
        elif PEOPLE.get(by) != "mechanic" or not notes.strip():
            error = ValidationError
        else:
            error = None
        self.expect(error, lambda: lifecycle.resolve(
            self.conn, wid, resolved_by=by, notes=notes, now=self.now()))
        if error is None:
            m.status = "resolved"

    @rule()
    def next_day(self):
        self.today += timedelta(days=1)

    # --- invariants, checked after every step -----------------------------

    @invariant()
    def clearance_follows_the_rule(self):
        for a in AIRCRAFT:
            expected = any(m.aircraft_id == a and m.severity == "high" and m.status != "resolved"
                           for m in self.model.values())
            assert clearance.aircraft_status(self.conn, a, self.today).grounded is expected, f"aircraft {a}"
        fleet = {s.aircraft["id"]: s.grounded for s in clearance.fleet_status(self.conn, self.today)}
        assert fleet == {a: clearance.aircraft_status(self.conn, a, self.today).grounded for a in AIRCRAFT}

    @invariant()
    def database_matches_model(self):
        rows = {r["id"]: r for r in self.conn.execute("SELECT * FROM writeup")}
        assert set(rows) == set(self.model)
        for wid, m in self.model.items():
            r = rows[wid]
            assert (r["aircraft_id"], r["severity"], r["status"], r["scheduled_for"]) == \
                   (m.aircraft_id, m.severity, m.status, m.scheduled_for), f"write-up {wid}"

    @invariant()
    def history_rebuilds_each_writeup(self):
        orphans = self.conn.execute(
            "SELECT count(*) FROM writeup_event WHERE writeup_id NOT IN (SELECT id FROM writeup)").fetchone()[0]
        assert orphans == 0
        for w in self.conn.execute("SELECT * FROM writeup"):
            events = self.conn.execute(
                "SELECT * FROM writeup_event WHERE writeup_id = ? ORDER BY id", (w["id"],)).fetchall()
            first, rest = events[0], events[1:]
            assert first["kind"] == "reported"
            assert (first["actor_id"], first["at"]) == (w["reported_by"], w["reported_at"])
            severity, status, scheduled_for, last_at = first["to_value"], "open", None, first["at"]
            for e in rest:
                assert status != "resolved", "nothing may happen after resolution"
                assert e["at"] >= last_at, "history is in time order"
                last_at = e["at"]
                if e["kind"] in ("scheduled", "rescheduled"):
                    assert e["kind"] == ("rescheduled" if status == "scheduled" else "scheduled")
                    assert e["from_value"] == scheduled_for and e["to_value"] != scheduled_for
                    status, scheduled_for = "scheduled", e["to_value"]
                elif e["kind"] == "severity_raised":
                    assert e["from_value"] == severity and RANK[e["to_value"]] > RANK[severity]
                    severity = e["to_value"]
                elif e["kind"] == "resolved":
                    assert status == "scheduled", "resolved without being scheduled"
                    assert (e["actor_id"], e["at"], e["note"]) == \
                           (w["resolved_by"], w["resolved_at"], w["resolution_notes"])
                    status = "resolved"
                else:
                    raise AssertionError(f"unknown event {e['kind']}")
            assert (severity, status, scheduled_for) == (w["severity"], w["status"], w["scheduled_for"])


MaintenanceMachine.TestCase.settings = settings(max_examples=300, stateful_step_count=40, deadline=None)
TestRandomLifecycle = MaintenanceMachine.TestCase
