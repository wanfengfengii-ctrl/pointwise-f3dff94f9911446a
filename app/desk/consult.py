from dataclasses import asdict, dataclass

from app.core import Fault, database, lookup, read_record
from app.intake.calls import get_call
from app.roster.availability import can_receive_consultation
from app.roster.seats import get_tenure

SCHEMA = '''
CREATE TABLE IF NOT EXISTS consultations (
    consult TEXT PRIMARY KEY, shift TEXT NOT NULL, call TEXT NOT NULL REFERENCES calls(call),
    source INTEGER NOT NULL, target INTEGER NOT NULL, phone TEXT NOT NULL,
    state TEXT NOT NULL, seq INTEGER
);
'''


@dataclass(frozen=True)
class Consultation:
    consult: str
    shift: str
    call: str
    source: int
    target: int
    phone: str
    state: str
    seq: int | None


def get_consultation(db, consult):
    row = lookup(db, 'SELECT * FROM consultations WHERE consult = ?', consult)
    if row is None:
        raise Fault('unknown_consult', 404)
    return read_record(Consultation, row)


def record_consultation_state(db, consult, state, seq=None):
    current = get_consultation(db, consult)
    if current.state in ('withdrawn', 'consumed') and current.state != state:
        return current
    if current.state == 'accepted' and state == 'offered':
        return current
    db.execute('UPDATE consultations SET state = ?, seq = ? WHERE consult = ?',
               (state, current.seq if seq is None else seq, consult))
    return get_consultation(db, consult)


def start_consultation(path, switch, call, consult, target):
    with database(path, write=True) as db:
        old = lookup(db, 'SELECT * FROM consultations WHERE consult = ?', consult)
        if old is not None:
            if (old['call'], old['target']) != (call, target):
                raise Fault('id_conflict')
            record = read_record(Consultation, old)
        else:
            admitted = get_call(db, call)
            hold = switch('interrupt_call', call=call)
            if hold is not None and hold['state'] == 'connected' and hold['resume_seq'] is None:
                raise Fault('interrupt_hold')
            line = switch('connection', call=call)
            if line is None or line['state'] != 'live':
                raise Fault('no_original_line')
            if not can_receive_consultation(db, admitted.shift, target, switch):
                raise Fault('target_unavailable')
            seat = get_tenure(db, target)
            db.execute('INSERT INTO consultations VALUES (?, ?, ?, ?, ?, ?, ?, NULL)',
                       (consult, admitted.shift, call, line['tenure'], target, seat.phone, 'opening'))
            record = get_consultation(db, consult)
    if record.state != 'opening':
        return record
    envelope = asdict(record)
    del envelope['state'], envelope['seq']
    result = switch('open_private', **envelope)
    with database(path, write=True) as db:
        return record_consultation_state(db, consult, result['state'], result['seq'])
