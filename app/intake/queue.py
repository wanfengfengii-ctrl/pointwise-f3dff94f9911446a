from dataclasses import dataclass

from app.core import lookup, read_record

SCHEMA = '''
CREATE TABLE IF NOT EXISTS waiting (
    call TEXT PRIMARY KEY REFERENCES calls(call), shift TEXT NOT NULL,
    seq INTEGER UNIQUE NOT NULL
);
CREATE INDEX IF NOT EXISTS queue_order ON waiting (shift, seq);
'''


@dataclass(frozen=True)
class QueueEntry:
    call: str
    shift: str
    seq: int


def enqueue(db, call):
    if call.state == 'waiting':
        db.execute('INSERT INTO waiting VALUES (?, ?, ?) ON CONFLICT(call) DO NOTHING',
                   (call.call, call.shift, call.seq))


def peek_waiting(db, shift):
    return read_record(QueueEntry, lookup(db, 'SELECT * FROM waiting WHERE shift = ? ORDER BY seq LIMIT 1', shift))


def remove_waiting(db, call):
    db.execute('DELETE FROM waiting WHERE call = ?', (call,))


def list_waiting(db, shift):
    return [read_record(QueueEntry, row) for row in db.execute(
        'SELECT * FROM waiting WHERE shift = ? ORDER BY seq', (shift,))]
