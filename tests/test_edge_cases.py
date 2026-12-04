"""Regression tests for problems found by trying to break the app."""

import sqlite3
from datetime import date

import pytest
from fastapi.testclient import TestClient

import db
import lifecycle
import seed
import web

TODAY = date(2026, 12, 3)
HUGE = "99999999999999999999"  # bigger than SQLite's largest integer


@pytest.fixture
def setup(tmp_path):
    path = tmp_path / "e.db"
    with db.session(path) as c:
        db.init(c)
        seed.seed_if_empty(c, TODAY)
    client = TestClient(web.create_app(path, today=lambda: TODAY),
                        raise_server_exceptions=False, follow_redirects=False)

    def q(sql, *args):
        with db.session(path) as c:
            return c.execute(sql, args).fetchone()[0]
    return client, q


REPORT = {"aircraft_id": "1", "title": "Loose panel", "severity": "high", "reported_by": "1"}


# --- odd ids never crash ---------------------------------------------------

@pytest.mark.parametrize("path", [f"/writeups/{HUGE}", f"/aircraft/{HUGE}"])
def test_huge_id_in_url_is_not_found(setup, path):
    client, _ = setup
    assert client.get(path).status_code == 404


@pytest.mark.parametrize("action", ["schedule", "severity", "resolve"])
def test_huge_id_in_post_url_is_not_found(setup, action):
    client, _ = setup
    assert client.post(f"/writeups/{HUGE}/{action}", data={}).status_code == 404


@pytest.mark.parametrize("field", ["aircraft_id", "reported_by"])
@pytest.mark.parametrize("value", [HUGE, "²", "١", "-1", "1.0", "0x1"])
def test_odd_ids_in_report_form_are_rejected(setup, field, value):
    client, q = setup
    before = q("SELECT count(*) FROM writeup")
    r = client.post("/writeups", data={**REPORT, field: value, "form_token": f"t-{field}-{value}"})
    assert r.status_code == 422
    assert q("SELECT count(*) FROM writeup") == before


@pytest.mark.parametrize("url, data", [
    ("/writeups/2/schedule", {"scheduled_for": "2026-12-05", "actor_id": "²"}),
    ("/writeups/2/severity", {"severity": "high", "actor_id": HUGE}),
    ("/writeups/9/resolve", {"resolved_by": HUGE, "notes": "x"}),
])
def test_odd_ids_in_action_forms_are_rejected(setup, url, data):
    client, _ = setup
    assert client.post(url, data=data).status_code == 422


# --- double-submitted report -------------------------------------------------

def test_double_submitted_report_creates_one_writeup(setup):
    client, q = setup
    before = q("SELECT count(*) FROM writeup")
    first = client.post("/writeups", data={**REPORT, "form_token": "abc"})
    second = client.post("/writeups", data={**REPORT, "form_token": "abc"})
    assert first.status_code == second.status_code == 303
    assert first.headers["location"] == second.headers["location"]
    assert q("SELECT count(*) FROM writeup") == before + 1
    assert q("SELECT count(*) FROM writeup_event WHERE kind = 'reported'") == before + 1


def test_report_without_token_is_rejected(setup):
    client, q = setup
    before = q("SELECT count(*) FROM writeup")
    r = client.post("/writeups", data=REPORT)
    assert r.status_code == 422 and "expired" in r.text
    assert 'name="form_token" value="' in r.text and 'value=""' not in r.text.split("form_token")[1][:20]
    assert q("SELECT count(*) FROM writeup") == before


def test_form_keeps_its_token_after_a_validation_error(setup):
    client, q = setup
    r = client.post("/writeups", data={**REPORT, "severity": "", "form_token": "keep-me"})
    assert r.status_code == 422 and 'value="keep-me"' in r.text


def test_new_report_forms_get_different_tokens(setup):
    client, _ = setup
    token = lambda: client.get("/writeups/new").text.split('name="form_token" value="')[1].split('"')[0]
    assert token() != token()


def test_parallel_submit_of_same_form_returns_the_winner(monkeypatch):
    """Both requests pass the 'already exists?' check before either inserts."""
    conn = db.connect(":memory:")
    db.init(conn)
    seed.seed_if_empty(conn, TODAY)
    args = dict(aircraft_id=1, title="t", description="", severity="high", reported_by=1, form_token="race")
    winner = lifecycle.create_writeup(conn, **args)

    real = lifecycle._by_token
    calls = iter([None])  # first check misses, as if the other request hadn't committed yet
    monkeypatch.setattr(lifecycle, "_by_token", lambda c, t: next(calls, real(c, t)))
    assert lifecycle.create_writeup(conn, **args) == winner
    assert conn.execute("SELECT count(*) FROM writeup WHERE form_token = 'race'").fetchone()[0] == 1


# --- stale schedule form -------------------------------------------------------

def test_stale_schedule_page_does_not_overwrite_another_date(setup):
    client, q = setup
    # A schedules write-up 2 (unscheduled) for the 5th.
    assert client.post("/writeups/2/schedule", data={
        "scheduled_for": "2026-12-05", "actor_id": "3", "seen_date": ""}).status_code == 303
    events = q("SELECT count(*) FROM writeup_event WHERE writeup_id = 2")
    # B's page still shows it unscheduled and picks the 10th.
    r = client.post("/writeups/2/schedule", data={
        "scheduled_for": "2026-12-10", "actor_id": "4", "seen_date": ""})
    assert r.status_code == 409 and "now 2026-12-05" in r.text
    assert q("SELECT scheduled_for FROM writeup WHERE id = 2") == "2026-12-05"
    assert q("SELECT count(*) FROM writeup_event WHERE writeup_id = 2") == events
    # After reloading, B can reschedule.
    assert client.post("/writeups/2/schedule", data={
        "scheduled_for": "2026-12-10", "actor_id": "4", "seen_date": "2026-12-05"}).status_code == 303
    assert q("SELECT scheduled_for FROM writeup WHERE id = 2") == "2026-12-10"


def test_double_submitted_schedule_logs_one_event(setup):
    client, q = setup
    data = {"scheduled_for": "2026-12-05", "actor_id": "3", "seen_date": ""}
    assert client.post("/writeups/2/schedule", data=data).status_code == 303
    assert client.post("/writeups/2/schedule", data=data).status_code == 303
    assert q("SELECT count(*) FROM writeup_event WHERE writeup_id = 2 AND kind LIKE '%schedul%'") == 1


def test_schedule_page_carries_the_date_it_showed(setup):
    client, _ = setup
    assert 'name="seen_date" value="2026-12-04"' in client.get("/writeups/6").text  # N104 hydraulic
    assert 'name="seen_date" value=""' in client.get("/writeups/2").text


# --- existing databases ---------------------------------------------------------

def test_database_from_before_form_token_is_upgraded(tmp_path):
    old_schema = "\n".join(line for line in db.SCHEMA.splitlines() if "form_token" not in line)
    conn = db.connect(tmp_path / "old.db")
    conn.executescript(old_schema)
    db.init(conn)
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(writeup)")}
    assert "form_token" in columns
    seed.seed_if_empty(conn, TODAY)
    with pytest.raises(sqlite3.IntegrityError):  # the unique index exists too
        conn.execute("UPDATE writeup SET form_token = 'same'")
    conn.close()
