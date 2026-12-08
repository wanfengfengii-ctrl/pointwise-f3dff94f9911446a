import json
from dataclasses import asdict, dataclass

from app.core import Fault, dump, lookup
from app.switch.connections import abandon_waiting, end_connection, get_connection, get_participant
from app.switch.consult_audio import close_private_leg, get_private_leg, live_private_leg
from app.switch.events import append_switch_event
from app.switch.interrupt import note_line_ended, note_waiting_ended

SCHEMA = '''
CREATE TABLE IF NOT EXISTS exits (
    action TEXT PRIMARY KEY, params TEXT NOT NULL, outcome TEXT NOT NULL
);
'''


@dataclass(frozen=True)
class ExitOutcome:
    action: str
    call: str
    effect: str
    seq: int | None
    answer_seq: int | None
    closed_consult: str | None


def get_exit_outcome(db, action):
    row = lookup(db, 'SELECT outcome FROM exits WHERE action = ?', action)
    return ExitOutcome(**json.loads(row['outcome'])) if row is not None else None


def _end_line(db, line):
    leg = live_private_leg(db, line.call)
    if leg is not None:
        close_private_leg(db, leg)
    seq = append_switch_event(db, line.shift, line.call, 'end', source=line.tenure, consult=line.consult)
    end_connection(db, line)
    return 'call_ended', seq, leg.consult if leg is not None else None


def _caller_exit(db, line, shift, call, registered):
    if line is None:
        abandon_waiting(db, shift, call, registered)
        return 'waiting_ended', append_switch_event(db, shift, call, 'waiting_exit'), None
    if line.state in ('live', 'paused'):
        return _end_line(db, line)
    return 'no_change', None, None


def _host_exit(db, line, shift, call, tenure):
    participant = get_participant(db, call, tenure)
    if participant is None:
        raise Fault('wrong_participant')
    if participant.state == 'active':
        return _end_line(db, line)
    if participant.state == 'released':
        db.execute("UPDATE participants SET state = 'exited' WHERE call = ? AND tenure = ?", (call, tenure))
        seq = append_switch_event(db, shift, call, 'participation_exit', source=tenure)
        return 'participation_ended', seq, None
    return 'no_change', None, None


def _consult_exit(db, shift, call, tenure, consult):
    leg = get_private_leg(db, consult)
    if leg is None or leg.call != call or leg.shift != shift or tenure not in (leg.source, leg.target):
        raise Fault('wrong_participant')
    if leg.state not in ('offered', 'accepted'):
        raise Fault('consult_inactive')
    seq = append_switch_event(db, shift, call, 'consult_exit', source=tenure, consult=consult)
    close_private_leg(db, leg, seq=seq)
    return 'consult_ended', seq, consult


def exit_participant(db, action, shift, call, registered, role, caller=None, tenure=None, consult=None):
    if role == 'caller':
        if caller is None or tenure is not None or consult is not None:
            raise Fault('invalid_exit_arguments', 400)
    elif role not in ('host', 'consult') or caller is not None or tenure is None or (role == 'consult') != (consult is not None):
        raise Fault('invalid_exit_arguments', 400)
    params = dump([shift, call, registered, role, caller, tenure, consult])
    old = lookup(db, 'SELECT params FROM exits WHERE action = ?', action)
    if old is not None:
        if old['params'] != params:
            raise Fault('id_conflict')
        return get_exit_outcome(db, action)
    line = get_connection(db, call)
    if line is not None and (line.shift, line.caller) != (shift, registered):
        raise Fault('wrong_call_identity')
    if role == 'caller':
        if caller != registered:
            raise Fault('wrong_participant')
        effect, seq, closed = _caller_exit(db, line, shift, call, registered)
    elif role == 'host':
        effect, seq, closed = _host_exit(db, line, shift, call, tenure)
    else:
        effect, seq, closed = _consult_exit(db, shift, call, tenure, consult)
    if effect == 'call_ended':
        note_line_ended(db, call)
    elif effect == 'waiting_ended':
        note_waiting_ended(db, call)
    outcome = ExitOutcome(action, call, effect, seq, line.answer_seq if line else None, closed)
    db.execute('INSERT INTO exits VALUES (?, ?, ?)', (action, params, dump(asdict(outcome))))
    return outcome
