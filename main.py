"""Start the app: `uv run main.py` (or `python main.py`).

Creates the SQLite database next to this file and loads demo data if it is empty.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import uvicorn

import clock
import db
import seed
import web

DEFAULT_DB = Path(__file__).parent / "maintenance.db"


def main() -> None:
    parser = argparse.ArgumentParser(description="Aircraft maintenance tracker")
    parser.add_argument("--reset", action="store_true", help="delete the database and reload demo data")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="database file")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    try:
        tz = clock.airline_tz()  # fail at startup, not on the first request
    except ValueError as e:
        raise SystemExit(str(e)) from None

    if args.reset:
        args.db.unlink(missing_ok=True)
    with db.session(args.db) as conn:
        db.init(conn)
        if seed.seed_if_empty(conn, clock.airline_today()):
            print(f"Loaded demo data into {args.db}", flush=True)

    print(f"Airline time zone: {tz.key} (set AIRLINE_TZ to change)", flush=True)
    print(f"\n  Open http://{args.host}:{args.port}\n", flush=True)
    uvicorn.run(web.create_app(args.db), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
