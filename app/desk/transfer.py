from dataclasses import asdict, dataclass

from app.core import Fault, Unavailable, database, lookup, read_record
from app.desk.acceptance import get_acceptance
from app.desk.consult import get_consultation, record_consultation_state
from app.desk.receipts import TransferReceipt, get_receipt, record_confirmed_outcome, register_pending
from app.intake.calls import get_call

SCHEMA = '''
CREATE TABLE IF NOT EXISTS transfer_requests (
    request TEXT PRIMARY KEY, call TEXT NOT NULL REFERENCES calls(call),
    consult TEXT NOT NULL REFERENCES consultations(consult), shift TEXT NOT NULL,
    source INTEGER NOT NULL, target INTEGER NOT NULL, phone TEXT NOT NULL
);
'''


@dataclass(frozen=True)
class TransferRequest:
    request: str
    call: str
    consult: str
    shift: str
    source: int
    target: int
    phone: str


def get_transfer_request(db, request):
    row = lookup(db, 'SELECT * FROM transfer_requests WHERE request = ?', request)
    if row is None:
        raise Fault('unknown_request', 404)
    return read_record(TransferRequest, row)


def _register(db, call, consult, request):
    old = lookup(db, 'SELECT * FROM transfer_requests WHERE request = ?', request)
    if old is not None:
        if (old['call'], old['consult']) != (call, consult):
            raise Fault('id_conflict')
        return read_record(TransferRequest, old)
    record = get_consultation(db, consult)
    if record.call != call:
        raise Fault('wrong_consultation')
    admitted = get_call(db, call)
    ticket = TransferRequest(request, call, consult, record.shift, record.source, record.target, record.phone)
    db.execute('INSERT INTO transfer_requests VALUES (?, ?, ?, ?, ?, ?, ?)',
               (request, call, consult, record.shift, record.source, record.target, record.phone))
    register_pending(db, request)
    if admitted.state == 'ended' or get_acceptance(db, consult) is None:
        denied = TransferReceipt(request, call, consult, 'rejected', source=record.source,
                                 target=record.target, reason='commitment_unavailable')
        record_confirmed_outcome(db, asdict(denied))
    return ticket


def confirm_transfer(db, ticket, result):
    actual = (result['request'], result['call'], result['consult'], result['source'], result['target'])
    expected = (ticket.request, ticket.call, ticket.consult, ticket.source, ticket.target)
    if actual != expected:
        raise Fault('inconsistent_receipt')
    if result['status'] == 'connected':
        if result['seq'] is None:
            raise Fault('inconsistent_receipt')
        record_consultation_state(db, ticket.consult, 'consumed', result['seq'])
    elif result['status'] != 'rejected' or result['seq'] is not None:
        raise Fault('inconsistent_receipt')
    return record_confirmed_outcome(db, result)


def submit_transfer(path, switch, call, consult, request):
    with database(path, write=True) as db:
        ticket = _register(db, call, consult, request)
        receipt = get_receipt(db, request)
    if receipt.status != 'pending':
        return receipt
    try:
        result = switch('handoff', **asdict(ticket))
    except Unavailable:
        with database(path) as db:
            return get_receipt(db, request)
    with database(path, write=True) as db:
        return confirm_transfer(db, ticket, result)
