from app.core import Fault, database, lookup
from app.desk.recovery import reconcile_pending_transfers
from app.intake.calls import list_unfinished
from app.intake.queue import list_waiting
from app.intake.shift import close_admission, get_shift
from app.review.reports import bind_report_request, find_shift_report, seal_report, verify_report_request
from app.review.timeline import build_host_intervals
from app.switch.events import SwitchEvent


def check_unfinished_calls(db, shift, active):
    if list_unfinished(db, shift) or list_waiting(db, shift) or active:
        raise Fault('unfinished_calls')
    if lookup(db, 'SELECT t.request FROM transfer_requests AS t JOIN transfer_receipts AS r USING (request) '
              'WHERE t.shift = ? AND r.outcome IS NULL LIMIT 1', shift):
        raise Fault('unresolved_transfer')


def close_shift(path, switch, shift, request):
    with database(path, write=True) as db:
        get_shift(db, shift)
        verify_report_request(db, shift, request)
        existing = find_shift_report(db, shift)
        if existing is not None:
            bind_report_request(db, shift, request)
            return existing
        if list_unfinished(db, shift) or list_waiting(db, shift):
            raise Fault('unfinished_calls')
    reconcile_pending_transfers(path, switch, shift)
    snapshot = switch('snapshot', shift=shift)
    with database(path, write=True) as db:
        check_unfinished_calls(db, shift, snapshot['active'])
        intervals = build_host_intervals([SwitchEvent(**event) for event in snapshot['events']])
        report = seal_report(db, shift, request, intervals)
        close_admission(db, shift)
        return report
