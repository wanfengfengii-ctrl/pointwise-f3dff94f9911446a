import json
from dataclasses import dataclass

from app.core import Fault, dump, lookup

SCHEMA = '''
CREATE TABLE IF NOT EXISTS transfer_receipts (
    request TEXT PRIMARY KEY REFERENCES transfer_requests(request), outcome TEXT
);
'''


@dataclass(frozen=True)
class TransferReceipt:
    request: str
    call: str
    consult: str
    status: str
    seq: int | None = None
    source: int | None = None
    target: int | None = None
    reason: str | None = None


def register_pending(db, request):
    db.execute('INSERT INTO transfer_receipts (request) VALUES (?)', (request,))


def record_confirmed_outcome(db, result):
    request = result['request']
    row = lookup(db, 'SELECT outcome FROM transfer_receipts WHERE request = ?', request)
    if row is None:
        raise Fault('unknown_request', 404)
    serialized = dump(result)
    if row['outcome'] is not None and row['outcome'] != serialized:
        raise Fault('inconsistent_receipt')
    db.execute('UPDATE transfer_receipts SET outcome = ? WHERE request = ?', (serialized, request))
    return get_receipt(db, request)


def get_receipt(db, request):
    row = lookup(db, 'SELECT t.call, t.consult, r.outcome FROM transfer_requests AS t '
                 'JOIN transfer_receipts AS r USING (request) WHERE t.request = ?', request)
    if row is None:
        raise Fault('unknown_request', 404)
    if row['outcome'] is not None:
        return TransferReceipt(**json.loads(row['outcome']))
    return TransferReceipt(request, row['call'], row['consult'], 'pending')
