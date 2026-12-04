# Decisions

## Questions I would have asked the PM, and my answers

| Question | My answer |
|---|---|
| What ends a grounding: scheduling the repair, starting it, or finishing it? | Only **resolving** it. A scheduled high-severity repair still grounds the aircraft, even after its date passes. |
| "Every issue needs to be scheduled": at report time? | No. Pilots don't know repair dates. A write-up starts unscheduled and is flagged on the fleet board. It **cannot be resolved until it is scheduled**, so every resolved issue has a repair date. |
| Can severity change after the report? | It can be **raised**, never lowered. Raising to high grounds the aircraft immediately. Lowering would clear an aircraft without a repair; that needs an approval step I didn't build. |
| Does an overdue medium/low repair ground the aircraft? | No. The brief grounds on high severity only. Overdue repairs are flagged. Real deferral limits (MEL) would ground some of them; that is out of scope. |
| Is "cleared to fly" only about write-ups? | In this app, yes. Scheduled inspections, airworthiness directives and crew/dispatch concerns are not modelled. The board says "cleared" in the brief's sense only. |
| Should severity have a default? | No. It is required with no default: a wrong guess could clear an aircraft that should be grounded. |
| Who can do what? | Anyone on the list can report, schedule and raise severity. Only a **mechanic** can resolve, and resolution notes are required. Without logins these names are self-declared. |
| Two people report the same defect? | Two write-ups, both of which must be resolved. Only a resubmit of the *same form* is deduplicated. Merging or voiding duplicates is next work. |
| Whose "today" counts for repair dates? | The **airline's** (`AIRLINE_TZ`, default America/New_York), not UTC. With UTC, after 7pm Eastern a crew couldn't schedule a repair for that night, and repairs turned overdue at 7pm. |
| How are times stored and shown? | Set by the server (never typed in, so history can't be backdated), stored in UTC, shown in the airline's zone, e.g. "Dec 3 9:26 PM EST". |
| Is a repair due today overdue? Can it be resolved early? | Not overdue until the day after. Resolving before the scheduled date is allowed. |
| Can write-ups be edited or deleted? | No. Changes happen only through the actions above, and every one is recorded. Resolved write-ups are final. |

## What I built

**Pages:** fleet board (status, why each aircraft is grounded, active issues by severity, unscheduled/overdue flags); aircraft page (blocking, active and resolved write-ups); write-up page (details, actions allowed in its current state, history timeline); report form.

**Actions:** report, schedule/reschedule, raise severity, resolve with mechanic sign-off.

**How correctness is enforced:**

- **Clearance is computed, never stored.** `clearance.py` derives it from the write-ups on every request. Every page uses it, so pages can't disagree and nothing can go stale.
- **One module changes write-ups.** `lifecycle.py` checks, in order: the write-up exists (404), its state allows the action (409), the input is valid (422).
- **Changes are guarded against concurrent edits.** Each update only applies if the row still holds the values that were read: its status, plus the date for a reschedule and the severity for a raise. If two people resolve at once, one succeeds and the other gets a 409.
- **Repeated and stale submits:**
  - A report form carries a one-time token stored with a unique index. Submitting it again returns the original write-up.
  - The schedule form sends the date it displayed. If someone changed it meanwhile, the request is refused with the current date. Resubmitting the date it already has does nothing.
- **Every change is recorded.** Each action writes a history entry (who, when, old and new value) in the same transaction as the change; if the entry can't be written, the change is rolled back. Database triggers refuse edits and deletes of history.
- **The database rejects inconsistent rows.** `CHECK` constraints: a resolved write-up must have a sign-off and a repair date; only known severities and statuses are allowed.
- **Odd input doesn't crash anything.** Ids are accepted only as plain digits within SQLite's range; anything else gets a 404 or 422.

**Tests:** 118, run in a few seconds and in CI on Linux and Windows (Python 3.11 and 3.13):

- table-driven clearance cases
- every lifecycle rule and rejection
- history and rollback, and the database constraints
- time zone boundaries (9pm and midnight Eastern, daylight saving)
- regression tests for each bug found by deliberately attacking the app
- HTTP flows against the demo data
- `tests/test_stateful.py` (Hypothesis): 300 random sequences of up to 40 steps, valid and invalid, including bad ids, stale pages, repeated submits and days passing. After every step it checks, against an independent model, that each action succeeded or failed as predicted, that every aircraft's clearance follows the rule, that the database matches, and that replaying each write-up's history rebuilds it.

As a one-off check (script not included), I planted 11 bugs one at a time. The stateful test caught 10. The 11th, a history entry written outside the change's transaction, only shows under concurrency, and the race tests in `test_lifecycle.py` caught it.

**Demo data:** five aircraft, one per clearance case. Their history is replayed through `lifecycle.py`, so it passes the same rules as real use.

**Process:** I built the clearance rule and its tests first, then the rest around it. Five bugs were found along the way and are fixed with regression tests.

Deliberately attacking the app (parallel requests, repeated submits, malformed ids and dates) found three:

- duplicate write-ups from a double submit
- a stale schedule page silently overwriting another person's date
- server errors on oversized or non-ASCII ids

Using it in the evening found two time zone problems:

- "today" was taken from UTC, which blocked same-day scheduling after 7pm Eastern
- times were shown in UTC, which made same-day scheduling look like the day before

## What I left out, and why

**Cut for time** (in the order I'd add them back):

- **Void and reopen.** Today a mistaken or duplicate report can only be "resolved", with a note explaining it, and a fix that fails needs a new write-up. This is the biggest gap.
- **Clearance at a past time** ("was N103TG cleared at 2pm yesterday?"). The history has the data; there is no page for it.
- **Assigning a repair** to a mechanic, a filtered write-up list, and a JSON API for other systems.

**Deliberately out of scope:** logins and permissions, deferral (MEL) rules, inspections and second sign-off, parts and labour, notifications, flight schedule integration, managing the fleet (it is seeded), per-station time zones.

**Known limitations:**

- **Names are chosen from a list, not authenticated.** Anyone can act as a mechanic. History records who was *chosen*, not who was logged in.
- **The fleet board does not refresh itself.** It is current when loaded; reload to see others' changes.
- **Failed form posts are not redirected.** Refreshing an error page resends the same request.
- **Rough edges:**
  - a non-numeric id in a URL (`/writeups/abc`) shows FastAPI's plain JSON error, not the app's "not found" page
  - text fields have no server-side length limit
  - repair dates far in the future are accepted
  - demo timestamps were chosen in UTC, so some display at early-morning Eastern times
- **SQLite and a single process.** Fine for one site and this demo. Running several servers needs a server database. The guarded updates carry over as they are.

## Next, with more time

1. **Void and reopen**, each with a required reason and recorded in history.
2. **Logins and roles**, so history records the authenticated user and only mechanics can resolve.
3. **Lowering severity** with approval by a second person.
4. **Deferral limits per severity**, so overdue items ground automatically where the rules require it.
5. **Live fleet board** (periodic refresh or server-sent events), and a JSON endpoint for dispatch.
