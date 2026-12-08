from dataclasses import dataclass

from app.core import Fault, database
from app.desk.consult import get_consultation, record_consultation_state


@dataclass(frozen=True)
class Decision:
    consult: str
    target: int
    state: str
    seq: int | None


def get_acceptance(db, consult):
    record = get_consultation(db, consult)
    if record.state == 'accepted':
        return Decision(record.consult, record.target, record.state, record.seq)
    return None


def decide_consultation(path, switch, consult, target, decision):
    with database(path) as db:
        record = get_consultation(db, consult)
    if record.target != target:
        raise Fault('wrong_participant')
    result = switch('private_decision', consult=consult, target=target, decision=decision)
    with database(path, write=True) as db:
        record_consultation_state(db, consult, result['state'], result['seq'])
    return Decision(consult, target, result['state'], result['seq'])
