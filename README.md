# Aircraft Maintenance

Tracks aircraft write-ups from report to repair and shows which aircraft are cleared to fly.

An aircraft is **grounded** while it has at least one **unresolved high-severity** write-up. Otherwise it is **cleared**.

## Run it

You need [uv](https://docs.astral.sh/uv/getting-started/installation/): `brew install uv`, or `curl -LsSf https://astral.sh/uv/install.sh | sh`. On first run uv downloads a suitable Python and the dependencies.

From the project folder:

```sh
uv run main.py
```

Open http://127.0.0.1:8000. The first start creates `maintenance.db` next to `main.py` and loads demo data. No external services or accounts are needed.

| Option | Effect |
|---|---|
| `uv run main.py --reset` | Delete the database and reload the demo data |
| `uv run main.py --port 8001` | Use another port |
| `AIRLINE_TZ=Europe/London uv run main.py` | Airline time zone for "today" and displayed times (default `America/New_York`) |

Run the tests (a few seconds):

```sh
uv run pytest
```

**Without uv** (Python 3.11 or newer):

```sh
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python main.py                     # tests: pytest
```

## Try it

The fleet board (`/`) lists every aircraft as **CLEARED** or **GROUNDED**, grounded first. It shows the write-ups that ground each aircraft and flags unscheduled and overdue repairs. Times are shown in the airline's time zone.

The demo data is relative to today:

| Aircraft | State | Why |
|---|---|---|
| N101TG | Cleared | A high-severity issue last week, since resolved |
| N102TG | Cleared, with warnings | Only medium/low issues: one unscheduled, one overdue |
| N103TG | Grounded | Cracked window reported as medium, raised to high, not yet scheduled |
| N104TG | Grounded | High issue scheduled for tomorrow; scheduling doesn't clear it |
| N105TG | Grounded | Two high issues: one resolved, one still open |

Walkthrough:

1. **Ground an aircraft.** On N101TG click **Report issue**, choose **high**, pick a reporter and submit. The fleet board shows N101TG grounded.
2. **Try to resolve it.** The write-up page offers no resolve form yet: "Schedule the repair before it can be resolved."
3. **Schedule it.** Pick a repair date (today or later) and **Your name**. N101TG stays grounded.
4. **Resolve it.** Under **Resolve**, choose a mechanic and describe the fix. N101TG is cleared.
5. **Raise a severity.** Open N102TG's *Cabin PA inaudible* (medium) and raise it to high. N102TG is grounded immediately. Lowering is not offered.
6. **Read the history.** Each write-up page ends with a timeline of who did what and when. N103TG's window shows the raise from medium to high; N104TG's hydraulic issue shows a reschedule.

Awkward cases to try:

- **Stale page.** Open an unscheduled write-up in two tabs. Schedule it in one, then pick a different date in the other. The second is refused with the current date instead of overwriting it.
- **Double submit.** Double-click **Report write-up**. One write-up is created.
- **Input sent straight to the server**, bypassing the browser's checks. Each is rejected with 422 and changes nothing:

  ```sh
  curl -s -o /dev/null -w '%{http_code}\n' -d scheduled_for=2020-01-01 -d actor_id=3 http://127.0.0.1:8000/writeups/2/schedule
  curl -s -o /dev/null -w '%{http_code}\n' -d resolved_by=1 -d notes=fixed http://127.0.0.1:8000/writeups/9/resolve
  ```

  The first is a past repair date. The second is a pilot (person 1) trying to sign off N105TG's tire repair.

## Code map

| File | Role |
|---|---|
| `clearance.py` | The grounding rule. Computed on every request, never stored. |
| `lifecycle.py` | The only code that changes a write-up: report, schedule, raise severity, resolve. Each change and its history entry are saved in one transaction. |
| `schema.sql` | Tables, `CHECK` constraints that reject inconsistent write-ups, and triggers that make the history append-only. |
| `web.py` | Routes. Parse the form, call `lifecycle`/`clearance`, render a template. |
| `clock.py` | The airline's "today" and time display, from `AIRLINE_TZ`. |
| `db.py` | SQLite connection and schema setup. |
| `seed.py` | Demo data, created by replaying its history through `lifecycle.py`. |
| `main.py` | Entry point and command-line options. |
| `templates/`, `static/` | Server-rendered HTML and CSS. No JavaScript. |
| `tests/` | Clearance cases, lifecycle rules, history, time zones, edge cases, HTTP flows, and a randomized stateful test. |

GitHub Actions runs the tests on every push, on Linux and Windows with Python 3.11 and 3.13.

[DECISIONS.md](DECISIONS.md) covers the product questions, trade-offs and limits.
