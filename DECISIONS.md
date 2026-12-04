# Decisions

## Approach

Correctness of "is this aircraft cleared?" mattered more than features, so I built and tested that rule first, then built the rest around it.

- **Clearance is computed, never stored.** There is no `grounded` column to forget to update. Every page asks `clearance.py`, so the fleet board, aircraft page and write-up page can't disagree.
- **Server-rendered pages, no JavaScript.** Every page load reads the database, so what you see is current. Every form posts and then redirects, so refreshing doesn't resubmit.
- **One module changes write-ups** (`lifecycle.py`). Each change is a single guarded `UPDATE … WHERE status = <expected>`. If two people resolve the same write-up at once, or a form is submitted twice, the second gets a clear "already resolved" or "someone else changed this" message instead of silently winning.
- **The database enforces the invariants too.** `CHECK` constraints make it impossible to store a resolved write-up without a sign-off, or a resolved write-up that was never scheduled.
- **Stack:** Python, FastAPI, Jinja2, SQLite through the standard library (no ORM, so the rules are visible as plain SQL). `uv run main.py` is the only setup.

## Questions I would have asked the PM, and how I answered them

| Question | My answer |
|---|---|
| What ends the grounding: scheduling, starting the repair, or finishing it? | Only **resolving** it. A scheduled repair still leaves the aircraft grounded. |
| "Every issue needs to be scheduled": at report time? | No. Pilots don't know repair dates. A write-up starts **unscheduled** and is flagged on the fleet board until someone schedules it. It **can't be resolved until it's scheduled**, so every issue gets scheduled. |
| Can severity change after the report? | It can be **raised**, never lowered. Raising to high grounds the aircraft immediately. Lowering would let someone clear an aircraft without fixing anything; that needs an approval workflow I didn't build. |
| Does an overdue medium/low repair ground the aircraft? | No, the brief says only high severity grounds. It's flagged **overdue**. Real airlines have deferral limits (MEL) that would ground it; that's future work. |
| Is a missing severity OK, with a default? | No. Severity is required with no default, because a wrong guess could clear an aircraft that should be grounded. |
| Who can resolve a write-up? | Only a **mechanic**, with notes on what was done. Anyone can report. |
| Who sets the timestamps? | The server, so history can't be backdated. They're stored in UTC and shown in the airline's time zone, e.g. "Dec 3 9:26 PM EST". Shown in UTC, a repair scheduled at 9:26pm Eastern on Dec 3 for Dec 3 looked like it was scheduled for the day before. |
| Whose "today" counts for repair dates? | The **airline's**, set by `AIRLINE_TZ` (default America/New_York). With UTC, after 7pm Eastern it's already tomorrow, so a night crew couldn't schedule a repair for tonight and repairs would turn overdue at 7pm. Repair dates can't be before the airline's today. |
| Is "due today" overdue? | No. Overdue starts the day after the scheduled date. |
| Can a repair be resolved before its scheduled date? | Yes. Fixing it early is good. |
| Can write-ups be deleted or edited after resolution? | No. Resolved write-ups are final. There is no delete. |

## What I built

- Fleet board: every aircraft's status, why it's grounded, active issues by severity, unscheduled and overdue flags.
- Aircraft page: status, blocking issues, active and resolved write-ups.
- Report a write-up; schedule or reschedule; raise severity; resolve with mechanic sign-off.
- **Event log and timeline.** Every change (reported, scheduled, rescheduled, severity raised, resolved) is recorded in `writeup_event` with who, when, and the old and new values, and shown as a history on the write-up page.
  - It's written in the **same transaction** as the change, so a write-up and its history can't disagree: if the log can't be written, the change is rolled back.
  - It's **append-only**: database triggers refuse any edit or delete, even from code with a bug.
  - Every change needs a person. There's still no login, so scheduling and raising severity ask "Your name", like reporting and resolving already did.
  - A change that is rejected, or that loses a race with another user, writes no event.
- **Protection against double submits and stale pages**, found by deliberately trying to break the app:
  - Each report form carries a one-time token. Submitting it twice, even from 20 parallel requests, creates one write-up. Without this, a duplicate high write-up would keep an aircraft grounded until someone "resolved" a repair that never existed.
  - The schedule form sends the date the page showed. If someone else changed it since, the change is refused with a message instead of silently overwriting their date. Submitting the same date again is a no-op, so it doesn't log a fake change.
  - Resolving and raising severity were already safe: a second attempt is refused, and parallel attempts let exactly one through.
  - Odd ids (huge numbers, characters like `²`) in links or forms get a "not found" or validation message instead of a server error.
- 118 tests: the clearance cases, every lifecycle rule and rejection, the event log, the database constraints, the edge cases above, time zones, and end-to-end flows over HTTP.
- **A randomized test** ([tests/test_stateful.py](tests/test_stateful.py)) using Hypothesis. Each run tries 300 random sequences of up to 40 steps: reports, schedules, severity raises and resolves, plus double submits, stale pages, bad ids and the date moving forward. It keeps its own simple model of what should happen, written independently of the app. After every step it checks that the action succeeded or failed as the model predicted, that every aircraft's clearance follows the brief's rule, that the database matches the model, and that replaying each write-up's history rebuilds it exactly. To make sure it can actually fail, I planted 11 bugs one at a time, such as "scheduling clears the aircraft" or "a pilot can resolve". It catches 10. The 11th, an event written outside the change's transaction, only shows when two people race, and the race tests catch it.
- Five demo aircraft, each showing a different clearance case. Their history is replayed through the same lifecycle code the app uses, so the demo timelines are real.

## What I left out, and why

Cut to fit the time box, roughly in the order I'd add them back:

- **Void and reopen.** Void a duplicate or mistaken write-up (with a reason); reopen a resolved one when the fix didn't hold (re-grounds if high).
- **Clearance at a past time** ("was N103TG cleared at 14:00 yesterday?"). The event log has the data; there's no page for it yet.
- **Assigning repairs** to a specific mechanic.
- **Write-up list page** with filters (needs scheduling, overdue, by severity).
- **JSON API** for fleet status, for other systems such as flight dispatch.

Known rough edges, left as they are because they don't affect correctness:

- A non-numeric id in a link (`/writeups/abc`) shows FastAPI's plain JSON error instead of the app's "not found" page.
- There's no server-side length limit on text fields, and repair dates far in the future (up to year 9999) are accepted.
- There's no protection against cross-site form posts; that comes with real logins.

Deliberately out of scope for a first version:

- Real authentication and permissions.
- MEL/deferral rules, required inspections and a second sign-off before return to service.
- Parts, labour, costs, attachments and photos.
- Flight schedule integration and notifications.
- Adding or retiring aircraft (the fleet is seeded).
- Per-station time zones. The whole airline uses one zone (`AIRLINE_TZ`).

## Next, with more time

1. Void and reopen, each recorded in the event log.
2. Real users and roles, so the person on each event is the one logged in, not picked from a list, and only authorised roles can resolve.
3. Lowering severity through an approval step by a second person.
4. Deferral limits per severity, so overdue issues can ground automatically where the rules require it.
5. Auto-refresh on the fleet board, and a JSON endpoint for dispatch.
