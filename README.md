# Aircraft Maintenance

Track aircraft write-ups from report to repair, and see at any moment which aircraft are cleared to fly.

## Run it

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) (`brew install uv`, or `curl -LsSf https://astral.sh/uv/install.sh | sh`). It installs the right Python and dependencies automatically.

```sh
uv run main.py
```

Open http://127.0.0.1:8000. On first start the app creates `maintenance.db` and loads demo data.

To start over with fresh demo data: `uv run main.py --reset`

Run the tests: `uv run pytest`

**Without uv** (Python 3.11 or newer):

```sh
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python main.py      # tests: pytest
```

No external services. Optional: `AIRLINE_TZ` sets the airline's time zone for repair dates and displayed times (default `America/New_York`), e.g. `AIRLINE_TZ=Europe/London uv run main.py`.

## Try it

The fleet board (`/`) shows each aircraft as **CLEARED** or **GROUNDED**. Grounded aircraft come first, with the write-ups that ground them.

The demo fleet covers each case:

| Aircraft | Shows |
|---|---|
| N101TG | A high-severity issue fixed last week. **Cleared.** |
| N102TG | Only medium/low issues, one overdue, one unscheduled. **Cleared**, with warnings. |
| N103TG | A cracked window just reported, not scheduled. **Grounded.** |
| N104TG | A high issue scheduled for tomorrow. Still **grounded**: scheduling isn't fixing. |
| N105TG | Two high issues, one fixed. Still **grounded** by the other. |

Things to try:

1. **Ground an aircraft.** On N101TG, click *Report issue* and report a **high** write-up. Back on the fleet board it is grounded.
2. **Try to resolve it right away.** The write-up page asks you to schedule it first.
3. **Schedule, then resolve.** Pick a date, then sign it off as a mechanic with notes. N101TG is cleared again.
4. **Raise a severity.** Open N102TG's *Cabin PA inaudible* (medium) and raise it to high. N102TG is grounded at once.
5. **Clear N105TG.** Its tire write-up is already scheduled. Resolve it and the aircraft is cleared.
6. **Read the history.** Every write-up page ends with a timeline of who did what and when. N103TG's cracked window shows it reported as medium, then raised to high.

## The rule

An aircraft is **grounded** while at least one **high-severity** write-up on it is **unresolved**. Otherwise it is **cleared**. All of this lives in [`clearance.py`](clearance.py); see [DECISIONS.md](DECISIONS.md) for the reasoning.

## Code map

| File | Role |
|---|---|
| `clearance.py` | The grounding rule. Computed on every request, never stored. |
| `lifecycle.py` | The only code that changes a write-up: create, schedule, raise severity, resolve. Each change and its event-log entry are saved together. |
| `schema.sql` | Tables, plus `CHECK` constraints that reject inconsistent rows even if the code has a bug, and triggers that keep the event log append-only. |
| `web.py` | Routes. Parse the form, call the two modules above, render a template. |
| `seed.py` | Demo data. |
| `main.py` | Entry point. |
| `clock.py` | The airline's "today", from `AIRLINE_TZ`. |
| `tests/` | Clearance cases, lifecycle rules, the event log, time zones, and end-to-end HTTP tests. |
