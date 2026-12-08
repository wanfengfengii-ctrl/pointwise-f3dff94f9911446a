import json
from dataclasses import dataclass

from app.core import Fault, dump, lookup, read_record
from app.switch.events import append_switch_event

SCHEMA = '''
CREATE TABLE IF NOT EXISTS connections (
    call TEXT PRIMARY KEY, shift TEXT NOT NULL, caller TEXT NOT NULL, state TEXT NOT NULL,
    tenure INTEGER, phone TEXT, answer_seq INTEGER REFERENCES events(seq), consult TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS live_phone ON connections(phone) WHERE state = 'live';
CREATE TABLE IF NOT EXISTS participants (
    call TEXT REFERENCES connections(call), tenure INTEGER, state TEXT NOT NULL,
    PRIMARY KEY (call, tenure)
);
CREATE TABLE IF NOT EXISTS answers (
    attempt TEXT PRIMARY KEY, params TEXT NOT NULL, outcome TEXT NOT NULL
);
'''


@dataclass(frozen=True)
class Connection:
    call: str
    shift: str
    caller: str
    state: str
    tenure: int | None
    phone: str | None
    answer_seq: int | None
    consult: str | None


@dataclass(frozen=True)
class Participant:
    call: str
    tenure: int
    state: str


def get_connection(db, call):
    return read_record(Connection, lookup(db, 'SELECT * FROM connections WHERE call = ?', call))


def get_participant(db, call, tenure):
    return read_record(Participant, lookup(db, 'SELECT * FROM participants WHERE call = ? AND tenure = ?', call, tenure))


def list_active_calls(db, shift):
    return [read_record(Connection, row) for row in db.execute(
        "SELECT * FROM connections WHERE shift = ? AND state = 'live' ORDER BY answer_seq", (shift,))]


def get_seat_occupancy(db, phone):
    formal = lookup(db, "SELECT call, tenure FROM connections WHERE phone = ? AND state = 'live'", phone)
    if formal is not None:
        return {'kind': 'formal', **dict(formal)}
    private = lookup(db, "SELECT call, target AS tenure, consult FROM private_legs "
                     "WHERE phone = ? AND state IN ('offered', 'accepted')", phone)
    if private is not None:
        return {'kind': 'private', **dict(private)}
    return None


def is_reserved(db, call):
    return lookup(db, "SELECT request FROM interrupt_legs WHERE waiting = ? AND state = 'offered' "
                  "AND policy = 'offer' LIMIT 1", call) is not None


def answer_call(db, attempt, shift, call, caller, tenure, phone):
    params = dump([shift, call, caller, tenure, phone])
    old = lookup(db, 'SELECT * FROM answers WHERE attempt = ?', attempt)
    if old is not None:
        if old['params'] != params:
            raise Fault('id_conflict')
        return json.loads(old['outcome'])
    current = get_connection(db, call)
    if current is not None:
        if (current.shift, current.caller) != (shift, caller):
            raise Fault('wrong_call_identity')
        status = 'answered' if current.state in ('live', 'paused') else 'ended'
        outcome = {'call': call, 'status': status, 'seq': current.answer_seq}
    elif get_seat_occupancy(db, phone) is not None or is_reserved(db, call):
        outcome = {'call': call, 'status': 'busy', 'seq': None}
    else:
        seq = append_switch_event(db, shift, call, 'answer', target=tenure)
        db.execute('INSERT INTO connections VALUES (?, ?, ?, ?, ?, ?, ?, NULL)',
                   (call, shift, caller, 'live', tenure, phone, seq))
        db.execute('INSERT INTO participants VALUES (?, ?, ?)', (call, tenure, 'active'))
        outcome = {'call': call, 'status': 'answered', 'seq': seq}
    db.execute('INSERT INTO answers VALUES (?, ?, ?)', (attempt, params, dump(outcome)))
    return outcome


def move_host(db, connection, tenure, phone, consult):
    db.execute("UPDATE participants SET state = 'released' WHERE call = ? AND tenure = ?",
               (connection.call, connection.tenure))
    db.execute('INSERT INTO participants VALUES (?, ?, ?)', (connection.call, tenure, 'active'))
    db.execute('UPDATE connections SET tenure = ?, phone = ?, consult = ? WHERE call = ?',
               (tenure, phone, consult, connection.call))


def end_connection(db, connection):
    db.execute("UPDATE participants SET state = 'exited' WHERE call = ? AND tenure = ?",
               (connection.call, connection.tenure))
    db.execute("UPDATE connections SET state = 'ended', phone = NULL, tenure = NULL WHERE call = ?",
               (connection.call,))


def abandon_waiting(db, shift, call, caller):
    db.execute('INSERT INTO connections (call, shift, caller, state) VALUES (?, ?, ?, ?)',
               (call, shift, caller, 'ended'))
