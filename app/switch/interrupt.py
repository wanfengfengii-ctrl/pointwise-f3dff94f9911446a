from dataclasses import asdict, dataclass

from app.core import Fault, dump, lookup, read_record
from app.switch.connections import get_connection, get_participant
from app.switch.events import append_switch_event

SCHEMA = '''
CREATE TABLE IF NOT EXISTS interrupt_legs (
    request TEXT PRIMARY KEY,
    shift TEXT NOT NULL,
    original TEXT NOT NULL,
    waiting TEXT NOT NULL,
    caller TEXT NOT NULL,
    tenure INTEGER NOT NULL,
    phone TEXT NOT NULL,
    policy TEXT NOT NULL,
    state TEXT NOT NULL,
    params TEXT NOT NULL,
    answer_seq INTEGER,
    pause_seq INTEGER,
    resume_seq INTEGER
);
'''


@dataclass(frozen=True)
class InterruptLeg:
    request: str
    shift: str
    original: str
    waiting: str
    caller: str
    tenure: int
    phone: str
    policy: str
    state: str
    params: str
    answer_seq: int | None
    pause_seq: int | None
    resume_seq: int | None


def get_leg(db, request):
    return read_record(InterruptLeg, lookup(db, 'SELECT * FROM interrupt_legs WHERE request = ?', request))


def leg_for_call(db, call):
    return read_record(InterruptLeg, lookup(db,
        "SELECT * FROM interrupt_legs WHERE (original = ? OR waiting = ?) "
        "AND state IN ('offered', 'connected') ORDER BY request LIMIT 1", call, call))


def describe_leg(leg):
    if leg is None:
        return None
    return {key: value for key, value in asdict(leg).items() if key != 'params'}


def _check_original_line(db, shift, original, tenure, phone):
    line = get_connection(db, original)
    if (line is None or line.state != 'live' or line.shift != shift or line.tenure != tenure
            or line.phone != phone or line.consult is not None):
        raise Fault('no_original_line')
    participant = get_participant(db, original, tenure)
    if participant is None or participant.state != 'active':
        raise Fault('no_original_line')
    return line


def offer_leg(db, request, shift, original, waiting, caller, tenure, phone, policy):
    params = dump([shift, original, waiting, caller, tenure, phone, policy])
    old = get_leg(db, request)
    if old is not None:
        if old.params != params:
            raise Fault('id_conflict')
        return old
    _check_original_line(db, shift, original, tenure, phone)
    if get_connection(db, waiting) is not None:
        raise Fault('waiting_unavailable')
    db.execute('INSERT INTO interrupt_legs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
               (request, shift, original, waiting, caller, tenure, phone, policy, 'offered', params,
                None, None, None))
    return get_leg(db, request)


def connect_leg(db, request, shift, original, waiting, caller, tenure, phone, policy):
    params = dump([shift, original, waiting, caller, tenure, phone, policy])
    leg = get_leg(db, request)
    if leg is None:
        raise Fault('unknown_request', 404)
    if leg.params != params:
        raise Fault('id_conflict')
    if leg.state == 'connected':
        return leg
    if leg.state == 'cancelled':
        raise Fault('interrupt_cancelled')
    _check_original_line(db, shift, original, tenure, phone)
    if lookup(db, "SELECT consult FROM private_legs WHERE call = ? AND state IN ('offered', 'accepted')",
              original) is not None:
        raise Fault('consult_in_progress')
    if get_connection(db, waiting) is not None:
        db.execute("UPDATE interrupt_legs SET state = 'cancelled' WHERE request = ?", (request,))
        raise Fault('interrupt_forfeited')
    answer_seq = append_switch_event(db, shift, waiting, 'answer', target=tenure)
    pause_seq = append_switch_event(db, shift, original, 'pause', source=tenure)
    db.execute("UPDATE connections SET state = 'paused' WHERE call = ?", (original,))
    db.execute('INSERT INTO connections VALUES (?, ?, ?, ?, ?, ?, ?, NULL)',
               (waiting, shift, caller, 'live', tenure, phone, answer_seq))
    db.execute('INSERT INTO participants VALUES (?, ?, ?)', (waiting, tenure, 'active'))
    db.execute("UPDATE interrupt_legs SET state = 'connected', answer_seq = ?, pause_seq = ? WHERE request = ?",
               (answer_seq, pause_seq, request))
    return get_leg(db, request)


def note_line_ended(db, call):
    db.execute("UPDATE interrupt_legs SET state = 'cancelled' "
               "WHERE state = 'offered' AND (original = ? OR waiting = ?)", (call, call))
    leg = read_record(InterruptLeg, lookup(db,
        "SELECT * FROM interrupt_legs WHERE waiting = ? AND state = 'connected' AND resume_seq IS NULL",
        call))
    if leg is None:
        return
    original = get_connection(db, leg.original)
    if original is None or original.state != 'paused':
        return
    seq = append_switch_event(db, leg.shift, leg.original, 'resume', target=leg.tenure)
    db.execute("UPDATE connections SET state = 'live' WHERE call = ?", (leg.original,))
    db.execute('UPDATE interrupt_legs SET resume_seq = ? WHERE request = ?', (seq, leg.request))


def note_waiting_ended(db, call):
    db.execute("UPDATE interrupt_legs SET state = 'cancelled' WHERE state = 'offered' AND waiting = ?",
               (call,))
