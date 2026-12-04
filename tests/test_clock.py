"""'Today' is the airline's calendar day, not UTC's."""

from uuid import uuid4
from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

import clock
import db
import seed
import web

# 9pm EST on 3 Dec 2026 is already 02:00 on 4 Dec in UTC.
NINE_PM_EST = datetime(2026, 12, 4, 2, 0, tzinfo=timezone.utc)


@pytest.fixture
def at_9pm_est(monkeypatch):
    monkeypatch.delenv("AIRLINE_TZ", raising=False)
    monkeypatch.setattr(clock, "utc_now", lambda: NINE_PM_EST)


@pytest.mark.parametrize("utc, tz, expected", [
    (NINE_PM_EST, None, date(2026, 12, 3)),                                     # 9pm EST: still the 3rd
    (datetime(2026, 12, 4, 4, 59, tzinfo=timezone.utc), None, date(2026, 12, 3)),  # 11:59pm EST
    (datetime(2026, 12, 4, 5, 0, tzinfo=timezone.utc), None, date(2026, 12, 4)),   # midnight EST
    (datetime(2026, 7, 4, 1, 0, tzinfo=timezone.utc), None, date(2026, 7, 3)),     # 9pm EDT in summer
    (NINE_PM_EST, "UTC", date(2026, 12, 4)),
    (NINE_PM_EST, "America/Los_Angeles", date(2026, 12, 3)),
])
def test_airline_today(monkeypatch, utc, tz, expected):
    monkeypatch.setattr(clock, "utc_now", lambda: utc)
    if tz:
        monkeypatch.setenv("AIRLINE_TZ", tz)
    else:
        monkeypatch.delenv("AIRLINE_TZ", raising=False)
    assert clock.airline_today() == expected


def test_unknown_time_zone_is_a_clear_error(monkeypatch):
    monkeypatch.setenv("AIRLINE_TZ", "Mars/Olympus_Mons")
    with pytest.raises(ValueError, match="AIRLINE_TZ"):
        clock.airline_tz()


def test_at_9pm_est_a_repair_can_still_be_scheduled_for_today(tmp_path, at_9pm_est):
    """End to end, using the app's real 'today' (no override)."""
    path = tmp_path / "t.db"
    with db.session(path) as conn:
        db.init(conn)
        seed.seed_if_empty(conn, clock.airline_today())
    client = TestClient(web.create_app(path))

    r = client.post("/writeups", data={"form_token": uuid4().hex, "aircraft_id": "1", "title": "Cracked windshield",
                                       "severity": "high", "reported_by": "1"})
    wid = int(str(r.url).rsplit("/", 1)[1])
    assert 'min="2026-12-03"' in r.text  # the date picker offers today, not tomorrow

    r = client.post(f"/writeups/{wid}/schedule", data={"scheduled_for": "2026-12-02", "actor_id": "3"})
    assert r.status_code == 422 and "past" in r.text

    r = client.post(f"/writeups/{wid}/schedule", data={"scheduled_for": "2026-12-03", "actor_id": "3"})
    assert r.status_code == 200 and "scheduled 2026-12-03" in r.text
    assert "overdue" not in r.text.split("<dl>")[1].split("</dl>")[0]  # due today is not overdue
