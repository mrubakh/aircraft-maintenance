"""HTTP routes. Thin: parse the form, call lifecycle/clearance, render a template.

No clearance or transition rules live here.
"""

from __future__ import annotations

import sqlite3
import uuid
from datetime import date
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

import clearance
import clock
import db
import lifecycle
from lifecycle import LifecycleError, NotFoundError

BASE = Path(__file__).parent
templates = Jinja2Templates(directory=BASE / "templates")
templates.env.filters["when"] = lambda s: s.replace("T", " ").replace("Z", " UTC") if s else ""


def _int(value: str) -> int | None:
    """A form id, or None. Plain ASCII digits only ('²' and '١' pass isdigit), within SQLite's range."""
    value = value.strip()
    if not (value.isascii() and value.isdigit()):
        return None
    n = int(value)
    return n if db.valid_id(n) else None


WRITEUP_SQL = """
    SELECT w.*, a.tail_number, a.model, r.name AS reporter, m.name AS resolver
    FROM writeup w
    JOIN aircraft a ON a.id = w.aircraft_id
    JOIN person r ON r.id = w.reported_by
    LEFT JOIN person m ON m.id = w.resolved_by
"""


def create_app(db_path: str | Path, today: Callable[[], date] = clock.airline_today) -> FastAPI:
    app = FastAPI(title="Aircraft Maintenance", docs_url=None, redoc_url=None)
    app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")

    def render(request, name, status_code=200, **context):
        return templates.TemplateResponse(request, name, context, status_code=status_code)

    def not_found(request, message):
        return render(request, "not_found.html", 404, message=message)

    # --- fleet board -----------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    def fleet(request: Request):
        with db.session(db_path) as conn:
            statuses = clearance.fleet_status(conn, today())
        return render(request, "fleet.html", statuses=statuses,
                      grounded=sum(s.grounded for s in statuses),
                      now=clock.utc_now().strftime("%Y-%m-%d %H:%M"),
                      airline_tz=clock.airline_tz().key)

    # --- aircraft --------------------------------------------------------

    @app.get("/aircraft/{aircraft_id}", response_class=HTMLResponse)
    def aircraft(request: Request, aircraft_id: int):
        if not db.valid_id(aircraft_id):
            return not_found(request, f"Aircraft #{aircraft_id} does not exist.")
        with db.session(db_path) as conn:
            status = clearance.aircraft_status(conn, aircraft_id, today())
            if status is None:
                return not_found(request, f"Aircraft #{aircraft_id} does not exist.")
            rows = conn.execute(WRITEUP_SQL + " WHERE w.aircraft_id = ? ORDER BY w.id DESC",
                                (aircraft_id,)).fetchall()
        active = [w for w in rows if clearance.is_active(w)]
        resolved = [w for w in rows if not clearance.is_active(w)]
        blocking_ids = {w["id"] for w in status.blocking}
        overdue_ids = {w["id"] for w in status.overdue}
        return render(request, "aircraft.html", status=status, active=active, resolved=resolved,
                      blocking_ids=blocking_ids, overdue_ids=overdue_ids)

    # --- report a write-up -----------------------------------------------

    def new_form(request, conn, values, error=None, status_code=200):
        if not values.get("form_token"):
            values["form_token"] = uuid.uuid4().hex
        return render(request, "writeup_new.html", status_code, error=error, values=values,
                      aircraft=conn.execute("SELECT * FROM aircraft ORDER BY tail_number").fetchall(),
                      people=conn.execute("SELECT * FROM person ORDER BY role, name").fetchall(),
                      severities=reversed(lifecycle.SEVERITIES))

    @app.get("/writeups/new", response_class=HTMLResponse)
    def writeup_new(request: Request, aircraft_id: str = ""):
        with db.session(db_path) as conn:
            return new_form(request, conn, {"aircraft_id": aircraft_id})

    @app.post("/writeups")
    def writeup_create(request: Request, aircraft_id: str = Form(""), title: str = Form(""),
                       description: str = Form(""), severity: str = Form(""),
                       reported_by: str = Form(""), form_token: str = Form("")):
        values = dict(aircraft_id=aircraft_id, title=title, description=description,
                      severity=severity, reported_by=reported_by, form_token=form_token)
        with db.session(db_path) as conn:
            try:
                wid = lifecycle.create_writeup(
                    conn, aircraft_id=_int(aircraft_id), title=title, description=description,
                    severity=severity, reported_by=_int(reported_by), form_token=form_token)
            except LifecycleError as e:
                return new_form(request, conn, values, str(e), e.status_code)
        return RedirectResponse(f"/writeups/{wid}", status_code=303)

    # --- one write-up ----------------------------------------------------

    def writeup_page(request, conn, writeup_id, error=None, status_code=200):
        if not db.valid_id(writeup_id):
            return not_found(request, f"Write-up #{writeup_id} does not exist.")
        w = conn.execute(WRITEUP_SQL + " WHERE w.id = ?", (writeup_id,)).fetchone()
        if w is None:
            return not_found(request, f"Write-up #{writeup_id} does not exist.")
        status = clearance.aircraft_status(conn, w["aircraft_id"], today())
        rank = lifecycle.SEVERITY_RANK[w["severity"]]
        return render(
            request, "writeup.html", status_code, w=w, status=status, error=error,
            today=today().isoformat(),
            overdue=clearance.is_overdue(w, today()),
            higher=[s for s in lifecycle.SEVERITIES if lifecycle.SEVERITY_RANK[s] > rank],
            people=conn.execute("SELECT * FROM person ORDER BY role, name").fetchall(),
            mechanics=conn.execute(
                "SELECT * FROM person WHERE role = 'mechanic' ORDER BY name").fetchall(),
            events=conn.execute(
                """SELECT e.*, p.name AS actor FROM writeup_event e
                   JOIN person p ON p.id = e.actor_id
                   WHERE e.writeup_id = ? ORDER BY e.id""", (writeup_id,)).fetchall())

    @app.get("/writeups/{writeup_id}", response_class=HTMLResponse)
    def writeup(request: Request, writeup_id: int):
        with db.session(db_path) as conn:
            return writeup_page(request, conn, writeup_id)

    def act(request: Request, writeup_id: int, action: Callable[[sqlite3.Connection], None]):
        with db.session(db_path) as conn:
            try:
                action(conn)
            except NotFoundError as e:
                return not_found(request, str(e))
            except LifecycleError as e:
                return writeup_page(request, conn, writeup_id, str(e), e.status_code)
        return RedirectResponse(f"/writeups/{writeup_id}", status_code=303)

    @app.post("/writeups/{writeup_id}/schedule")
    def writeup_schedule(request: Request, writeup_id: int, scheduled_for: str = Form(""),
                         actor_id: str = Form(""), seen_date: str = Form("")):
        # seen_date: the repair date the page showed ("" = not scheduled), to catch stale pages.
        return act(request, writeup_id, lambda c: lifecycle.schedule(
            c, writeup_id, scheduled_for, actor_id=_int(actor_id), today=today(),
            seen_date=seen_date.strip() or None))

    @app.post("/writeups/{writeup_id}/severity")
    def writeup_severity(request: Request, writeup_id: int, severity: str = Form(""),
                         actor_id: str = Form("")):
        return act(request, writeup_id, lambda c: lifecycle.raise_severity(
            c, writeup_id, severity, actor_id=_int(actor_id)))

    @app.post("/writeups/{writeup_id}/resolve")
    def writeup_resolve(request: Request, writeup_id: int, resolved_by: str = Form(""),
                        notes: str = Form("")):
        return act(request, writeup_id, lambda c: lifecycle.resolve(
            c, writeup_id, resolved_by=_int(resolved_by), notes=notes))

    return app
