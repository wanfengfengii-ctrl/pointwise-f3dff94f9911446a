from dataclasses import dataclass

from app.core import Fault
from app.intake.shift import get_shift, require_open
from app.roster.relief import handover_seat
from app.roster.seats import enroll_seat, find_current_seat, get_tenure


@dataclass(frozen=True)
class DutyState:
    tenure: int
    shift: str
    seat: str
    host: str
    phone: str
    state: str


def get_duty_state(db, tenure):
    row = get_tenure(db, tenure)
    return DutyState(row.tenure, row.shift, row.seat, row.host, row.phone, row.state)


def validate_duty(db, shift, seat, action, tenure, host, phone):
    if action == 'on':
        if host is None or phone is None or tenure is not None:
            raise Fault('invalid_duty_arguments', 400)
        require_open(db, shift)
        return None
    if action not in ('away', 'back', 'off', 'handover') or tenure is None or phone is not None:
        raise Fault('invalid_duty_arguments', 400)
    if (action == 'handover') != (host is not None):
        raise Fault('invalid_duty_arguments', 400)
    get_shift(db, shift)
    if action != 'off':
        require_open(db, shift)
    current = find_current_seat(db, shift, seat)
    if current is None or current.tenure != tenure:
        raise Fault('wrong_tenure')
    if action in ('away', 'back') and current.state != ('on' if action == 'away' else 'away'):
        raise Fault('invalid_duty_state')
    return current


def apply_duty(db, switch, shift, seat, action, tenure=None, host=None, phone=None):
    current = validate_duty(db, shift, seat, action, tenure, host, phone)
    if action == 'on':
        current = enroll_seat(db, shift, seat, host, phone)
    elif action in ('off', 'handover'):
        current = handover_seat(db, current, switch, host)
    else:
        state = 'away' if action == 'away' else 'on'
        db.execute('UPDATE tenures SET state = ? WHERE tenure = ?', (state, tenure))
    return get_duty_state(db, current.tenure)
