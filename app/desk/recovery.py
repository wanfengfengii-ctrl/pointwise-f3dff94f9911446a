from app.core import Unavailable, database
from app.desk.receipts import get_receipt
from app.desk.transfer import confirm_transfer, get_transfer_request


def reconcile_transfer(path, switch, request):
    with database(path) as db:
        ticket = get_transfer_request(db, request)
        receipt = get_receipt(db, request)
    if receipt.status != 'pending':
        return receipt
    try:
        result = switch('handoff_outcome', request=request)
    except Unavailable:
        result = None
    with database(path, write=result is not None) as db:
        if result is None:
            return get_receipt(db, request)
        return confirm_transfer(db, ticket, result)


def reconcile_pending_transfers(path, switch, shift):
    with database(path) as db:
        pending = [row['request'] for row in db.execute(
            'SELECT t.request FROM transfer_requests AS t JOIN transfer_receipts AS r USING (request) '
            'WHERE t.shift = ? AND r.outcome IS NULL ORDER BY t.request', (shift,))]
    return [reconcile_transfer(path, switch, request) for request in pending]
