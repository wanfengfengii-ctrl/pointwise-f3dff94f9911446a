from dataclasses import dataclass

from app.core import Fault, lookup, read_record

SCHEMA = '''
CREATE TABLE IF NOT EXISTS shifts (
    shift TEXT PRIMARY KEY, opened_at INTEGER NOT NULL, state TEXT NOT NULL
);
'''


@dataclass(frozen=True)
class Shift:
    shift: str
    opened_at: int
    state: str


def get_shift(db, shift):
    row = lookup(db, 'SELECT * FROM shifts WHERE shift = ?', shift)
    if row is None:
        raise Fault('unknown_shift', 404)
    return read_record(Shift, row)


def open_shift(db, shift, at):
    row = lookup(db, 'SELECT * FROM shifts WHERE shift = ?', shift)
    if row is not None:
        if row['opened_at'] != at:
            raise Fault('id_conflict')
        return read_record(Shift, row)
    db.execute('INSERT INTO shifts VALUES (?, ?, ?)', (shift, at, 'open'))
    return Shift(shift, at, 'open')


def require_open(db, shift):
    record = get_shift(db, shift)
    if record.state != 'open':
        raise Fault('shift_closed')
    return record


def close_admission(db, shift):
    require_open(db, shift)
    db.execute("UPDATE shifts SET state = 'closed' WHERE shift = ?", (shift,))
