from dataclasses import dataclass

from app.core import Fault, lookup, read_record
from app.switch.connections import get_connection, get_seat_occupancy

SCHEMA = '''
CREATE TABLE IF NOT EXISTS private_legs (
    consult TEXT PRIMARY KEY, shift TEXT NOT NULL, call TEXT NOT NULL REFERENCES connections(call),
    source INTEGER NOT NULL, target INTEGER NOT NULL, phone TEXT NOT NULL,
    state TEXT NOT NULL, seq INTEGER REFERENCES events(seq)
);
CREATE UNIQUE INDEX IF NOT EXISTS live_private_phone ON private_legs(phone)
    WHERE state IN ('offered', 'accepted');
CREATE UNIQUE INDEX IF NOT EXISTS live_private_call ON private_legs(call)
    WHERE state IN ('offered', 'accepted');
'''


@dataclass(frozen=True)
class ConsultLeg:
    consult: str
    shift: str
    call: str
    source: int
    target: int
    phone: str
    state: str
    seq: int | None


def get_private_leg(db, consult):
    return read_record(ConsultLeg, lookup(db, 'SELECT * FROM private_legs WHERE consult = ?', consult))


def live_private_leg(db, call):
    return read_record(ConsultLeg, lookup(db,
        "SELECT * FROM private_legs WHERE call = ? AND state IN ('offered', 'accepted')", call))


def open_private_leg(db, consult, shift, call, source, target, phone):
    old = get_private_leg(db, consult)
    if old is not None:
        if (old.shift, old.call, old.source, old.target, old.phone) != (shift, call, source, target, phone):
            raise Fault('id_conflict')
        return old
    line = get_connection(db, call)
    if line is None or line.state != 'live' or line.shift != shift or line.tenure != source:
        raise Fault('no_original_line')
    if line.consult is not None:
        raise Fault('already_transferred')
    if source == target or get_seat_occupancy(db, phone) is not None:
        raise Fault('target_busy')
    if live_private_leg(db, call) is not None:
        raise Fault('consult_in_progress')
    if lookup(db, "SELECT request FROM interrupt_legs WHERE (original = ? OR waiting = ?) "
              "AND state = 'connected' AND resume_seq IS NULL LIMIT 1", call, call) is not None:
        raise Fault('interrupt_hold')
    db.execute('INSERT INTO private_legs VALUES (?, ?, ?, ?, ?, ?, ?, NULL)',
               (consult, shift, call, source, target, phone, 'offered'))
    return get_private_leg(db, consult)


def consult_listeners(leg):
    if leg.state in ('offered', 'accepted'):
        return [leg.source, leg.target]
    return []


def set_private_decision(db, consult, target, decision):
    leg = get_private_leg(db, consult)
    if leg is None:
        raise Fault('unknown_consult', 404)
    if leg.target != target:
        raise Fault('wrong_participant')
    if decision not in ('accept', 'withdraw'):
        raise Fault('invalid_decision', 400)
    state = 'accepted' if decision == 'accept' else 'withdrawn'
    if leg.state == state:
        return leg
    if leg.state not in ('offered', 'accepted'):
        raise Fault('consult_inactive')
    return close_private_leg(db, leg, state)


def close_private_leg(db, leg, state='withdrawn', seq=None):
    db.execute('UPDATE private_legs SET state = ?, seq = ? WHERE consult = ?', (state, seq, leg.consult))
    return get_private_leg(db, leg.consult)
