from dataclasses import dataclass

from app.core import Fault, lookup, read_record

SCHEMA = '''
CREATE TABLE IF NOT EXISTS clock (id INTEGER PRIMARY KEY CHECK (id = 1), at INTEGER NOT NULL);
INSERT OR IGNORE INTO clock VALUES (1, 0);
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, shift TEXT NOT NULL, call TEXT NOT NULL,
    kind TEXT NOT NULL, at INTEGER NOT NULL, source INTEGER, target INTEGER, consult TEXT
);
CREATE INDEX IF NOT EXISTS events_by_shift ON events (shift, seq);
'''


@dataclass(frozen=True)
class SwitchEvent:
    seq: int
    shift: str
    call: str
    kind: str
    at: int
    source: int | None
    target: int | None
    consult: str | None


def now(db):
    return lookup(db, 'SELECT at FROM clock WHERE id = 1')['at']


def set_clock(db, at):
    if at < now(db):
        raise Fault('clock_reversal')
    db.execute('UPDATE clock SET at = ? WHERE id = 1', (at,))
    return at


def append_switch_event(db, shift, call, kind, source=None, target=None, consult=None):
    return db.execute('INSERT INTO events (shift, call, kind, at, source, target, consult) '
                      'VALUES (?, ?, ?, ?, ?, ?, ?)',
                      (shift, call, kind, now(db), source, target, consult)).lastrowid


def read_shift_events(db, shift):
    return [read_record(SwitchEvent, row) for row in db.execute(
        'SELECT * FROM events WHERE shift = ? ORDER BY seq', (shift,))]
