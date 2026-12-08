from dataclasses import dataclass

from app.core import Fault, lookup, read_record
from app.intake.shift import require_open

SCHEMA = '''
CREATE TABLE IF NOT EXISTS calls (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, call TEXT UNIQUE NOT NULL,
    shift TEXT NOT NULL REFERENCES shifts(shift), caller TEXT NOT NULL,
    arrived_at INTEGER NOT NULL, state TEXT NOT NULL, answer_seq INTEGER
);
CREATE INDEX IF NOT EXISTS calls_by_shift ON calls (shift, state, seq);
'''


@dataclass(frozen=True)
class Call:
    seq: int
    call: str
    shift: str
    caller: str
    arrived_at: int
    state: str
    answer_seq: int | None


def get_call(db, call):
    row = lookup(db, 'SELECT * FROM calls WHERE call = ?', call)
    if row is None:
        raise Fault('unknown_call', 404)
    return read_record(Call, row)


def admit_call(db, shift, call, caller, at):
    row = lookup(db, 'SELECT * FROM calls WHERE call = ?', call)
    if row is not None:
        if (row['shift'], row['caller'], row['arrived_at']) != (shift, caller, at):
            raise Fault('id_conflict')
        return read_record(Call, row)
    opened = require_open(db, shift)
    if at < opened.opened_at:
        raise Fault('call_before_shift')
    seq = db.execute('INSERT INTO calls (call, shift, caller, arrived_at, state) '
                     'VALUES (?, ?, ?, ?, ?)', (call, shift, caller, at, 'waiting')).lastrowid
    return Call(seq, call, shift, caller, at, 'waiting', None)


def mark_answered(db, call, seq):
    record = get_call(db, call)
    if record.answer_seq not in (None, seq):
        raise Fault('inconsistent_answer')
    state = 'answered' if record.state == 'waiting' else record.state
    db.execute('UPDATE calls SET state = ?, answer_seq = ? WHERE call = ?', (state, seq, call))


def mark_ended(db, call):
    db.execute("UPDATE calls SET state = 'ended' WHERE call = ?", (call,))


def list_unfinished(db, shift):
    rows = db.execute("SELECT * FROM calls WHERE shift = ? AND state != 'ended' ORDER BY seq", (shift,))
    return [read_record(Call, row) for row in rows]
