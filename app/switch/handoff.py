import json
from dataclasses import asdict, dataclass

from app.core import Fault, dump, lookup
from app.switch.connections import get_connection, get_participant, get_seat_occupancy, move_host
from app.switch.consult_audio import close_private_leg, get_private_leg
from app.switch.events import append_switch_event

SCHEMA = '''
CREATE TABLE IF NOT EXISTS handoffs (
    request TEXT PRIMARY KEY, params TEXT NOT NULL, outcome TEXT NOT NULL
);
'''


@dataclass(frozen=True)
class HandoffOutcome:
    request: str
    call: str
    consult: str
    status: str
    seq: int | None
    source: int
    target: int
    reason: str | None


def get_handoff_outcome(db, request):
    row = lookup(db, 'SELECT outcome FROM handoffs WHERE request = ?', request)
    return HandoffOutcome(**json.loads(row['outcome'])) if row is not None else None


def _rejection(db, line, leg, shift, call, consult, source, target, phone):
    if leg is None or leg.state != 'accepted':
        return 'commitment_unavailable'
    if (leg.shift, leg.call, leg.source, leg.target, leg.phone) != (shift, call, source, target, phone):
        return 'commitment_mismatch'
    if line is None or line.state != 'live' or line.shift != shift or line.tenure != source or line.consult is not None:
        return 'no_original_line'
    participant = get_participant(db, call, source)
    if participant is None or participant.state != 'active':
        return 'no_original_line'
    occupancy = get_seat_occupancy(db, phone)
    if occupancy != {'kind': 'private', 'call': call, 'tenure': target, 'consult': consult}:
        return 'target_unavailable'
    return None


def connect_handoff(db, request, shift, call, consult, source, target, phone):
    params = dump([shift, call, consult, source, target, phone])
    old = lookup(db, 'SELECT * FROM handoffs WHERE request = ?', request)
    if old is not None:
        if old['params'] != params:
            raise Fault('id_conflict')
        return HandoffOutcome(**json.loads(old['outcome']))
    line = get_connection(db, call)
    leg = get_private_leg(db, consult)
    reason = _rejection(db, line, leg, shift, call, consult, source, target, phone)
    seq = None
    if reason is None:
        seq = append_switch_event(db, shift, call, 'handoff', source=source, target=target, consult=consult)
        close_private_leg(db, leg, 'consumed', seq)
        move_host(db, line, target, phone, consult)
    status = 'connected' if reason is None else 'rejected'
    outcome = HandoffOutcome(request, call, consult, status, seq, source, target, reason)
    db.execute('INSERT INTO handoffs VALUES (?, ?, ?)', (request, params, dump(asdict(outcome))))
    return outcome
