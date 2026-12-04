-- The CHECK constraints are a second line of defence: even if application
-- code has a bug, the database refuses to store an inconsistent write-up.

CREATE TABLE IF NOT EXISTS aircraft (
    id          INTEGER PRIMARY KEY,
    tail_number TEXT NOT NULL UNIQUE,
    model       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS person (
    id   INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('pilot', 'mechanic'))
);

CREATE TABLE IF NOT EXISTS writeup (
    id               INTEGER PRIMARY KEY,
    aircraft_id      INTEGER NOT NULL REFERENCES aircraft(id),
    title            TEXT NOT NULL CHECK (length(trim(title)) > 0),
    description      TEXT NOT NULL DEFAULT '',
    severity         TEXT NOT NULL CHECK (severity IN ('high', 'medium', 'low')),
    status           TEXT NOT NULL DEFAULT 'open'
                     CHECK (status IN ('open', 'scheduled', 'resolved')),
    reported_by      INTEGER NOT NULL REFERENCES person(id),
    reported_at      TEXT NOT NULL,            -- UTC, ISO 8601
    scheduled_for    TEXT,                     -- date, YYYY-MM-DD
    resolved_by      INTEGER REFERENCES person(id),
    resolved_at      TEXT,                     -- UTC, ISO 8601
    resolution_notes TEXT,
    form_token       TEXT,                     -- one per report form, so a double submit can't create two

    -- 'open' means not yet scheduled. Scheduled and resolved write-ups always
    -- have a date, so nothing can be resolved without first being scheduled.
    CHECK ((status = 'open') = (scheduled_for IS NULL)),

    -- A write-up is resolved exactly when it has a sign-off.
    CHECK ((status = 'resolved') = (resolved_at IS NOT NULL
                                    AND resolved_by IS NOT NULL
                                    AND resolution_notes IS NOT NULL))
);

CREATE INDEX IF NOT EXISTS writeup_by_aircraft ON writeup (aircraft_id, status);
CREATE UNIQUE INDEX IF NOT EXISTS writeup_form_token ON writeup (form_token);

-- Who changed what, and when. Written in the same transaction as the change
-- itself, so a write-up and its history can never disagree.
CREATE TABLE IF NOT EXISTS writeup_event (
    id          INTEGER PRIMARY KEY,
    writeup_id  INTEGER NOT NULL REFERENCES writeup(id),
    at          TEXT NOT NULL,                 -- UTC, ISO 8601
    actor_id    INTEGER NOT NULL REFERENCES person(id),
    kind        TEXT NOT NULL CHECK (kind IN ('reported', 'scheduled', 'rescheduled',
                                              'severity_raised', 'resolved')),
    from_value  TEXT,
    to_value    TEXT,
    note        TEXT
);

CREATE INDEX IF NOT EXISTS writeup_event_by_writeup ON writeup_event (writeup_id, id);

-- Append-only: the database refuses edits and deletes.
CREATE TRIGGER IF NOT EXISTS writeup_event_no_update BEFORE UPDATE ON writeup_event
BEGIN SELECT RAISE(ABORT, 'writeup_event is append-only'); END;

CREATE TRIGGER IF NOT EXISTS writeup_event_no_delete BEFORE DELETE ON writeup_event
BEGIN SELECT RAISE(ABORT, 'writeup_event is append-only'); END;
