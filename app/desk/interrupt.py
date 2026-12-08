from dataclasses import dataclass

from app.core import Accepted, Fault, Unavailable, database, lookup, read_record
from app.intake.calls import get_call
from app.intake.dispatch import confirm_first_answer, drop_dispatch_attempt
from app.intake.queue import peek_waiting
from app.roster.seats import get_tenure

SCHEMA = '''
CREATE TABLE IF NOT EXISTS interrupt_tickets (
    request TEXT PRIMARY KEY,
    shift TEXT NOT NULL REFERENCES shifts(shift),
    original TEXT NOT NULL REFERENCES calls(call),
    waiting TEXT NOT NULL REFERENCES calls(call),
    caller TEXT NOT NULL,
    tenure INTEGER NOT NULL,
    phone TEXT NOT NULL,
    policy TEXT NOT NULL,
    status TEXT NOT NULL,
    registered INTEGER NOT NULL,
    answer_seq INTEGER,
    pause_seq INTEGER,
    resume_seq INTEGER
);
'''

POLICIES = ('offer', 'connect')


@dataclass(frozen=True)
class InterruptTicket:
    request: str
    shift: str
    original: str
    waiting: str
    caller: str
    tenure: int
    phone: str
    policy: str
    status: str
    registered: int
    answer_seq: int | None
    pause_seq: int | None
    resume_seq: int | None


def get_ticket(db, request):
    row = lookup(db, 'SELECT * FROM interrupt_tickets WHERE request = ?', request)
    if row is None:
        raise Fault('unknown_request', 404)
    return read_record(InterruptTicket, row)


def find_ticket(db, request):
    return read_record(InterruptTicket, lookup(db, 'SELECT * FROM interrupt_tickets WHERE request = ?', request))


def ticket_view(ticket):
    committed = ticket.status == 'connected' or (ticket.status == 'offered' and ticket.policy == 'offer')
    return {'request': ticket.request, 'policy': ticket.policy, 'status': ticket.status,
            'committed': committed, 'answer_seq': ticket.answer_seq,
            'pause_seq': ticket.pause_seq, 'resume_seq': ticket.resume_seq}


def _leg_payload(ticket):
    return {'request': ticket.request, 'shift': ticket.shift, 'original': ticket.original,
            'waiting': ticket.waiting, 'caller': ticket.caller, 'tenure': ticket.tenure,
            'phone': ticket.phone, 'policy': ticket.policy}


def _register_leg(path, switch, ticket, pending):
    try:
        switch('interrupt_offer', **_leg_payload(ticket))
    except Unavailable:
        raise Accepted(pending)
    with database(path, write=True) as db:
        db.execute('UPDATE interrupt_tickets SET registered = 1 WHERE request = ?', (ticket.request,))


def offer_interrupt(path, switch, station_policy, request, original, waiting, tenure, policy=None):
    if policy is not None and policy not in POLICIES:
        raise Fault('invalid_policy', 400)
    with database(path, write=True) as db:
        ticket = find_ticket(db, request)
        if ticket is not None:
            if (ticket.original, ticket.waiting, ticket.tenure) != (original, waiting, tenure):
                raise Fault('id_conflict')
            if policy is not None and policy != ticket.policy:
                raise Fault('id_conflict')
        else:
            original_call = get_call(db, original)
            waiting_call = get_call(db, waiting)
            if original_call.shift != waiting_call.shift:
                raise Fault('not_queue_head')
            shift = original_call.shift
            if original_call.state != 'answered':
                raise Fault('no_original_line')
            head = peek_waiting(db, shift)
            if waiting_call.state != 'waiting' or head is None or head.call != waiting:
                raise Fault('not_queue_head')
            if lookup(db, 'SELECT request FROM interrupt_tickets WHERE shift = ?', shift) is not None:
                raise Fault('interrupt_limit')
            seat = get_tenure(db, tenure)
            if seat.shift != shift:
                raise Fault('wrong_tenure')
            if lookup(db, "SELECT consult FROM consultations WHERE call = ? "
                      "AND state IN ('opening', 'offered', 'accepted')", original) is not None:
                raise Fault('consult_in_progress')
            line = switch('connection', call=original)
            if (line is None or line['state'] != 'live' or line['consult'] is not None
                    or line['tenure'] != tenure or line['phone'] != seat.phone):
                raise Fault('no_original_line')
            ticket = InterruptTicket(request, shift, original, waiting, waiting_call.caller,
                                     tenure, seat.phone, policy or station_policy, 'offered', 0,
                                     None, None, None)
            db.execute('INSERT INTO interrupt_tickets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                       (ticket.request, ticket.shift, ticket.original, ticket.waiting, ticket.caller,
                        ticket.tenure, ticket.phone, ticket.policy, ticket.status, ticket.registered,
                        None, None, None))
    if not ticket.registered:
        _register_leg(path, switch, ticket, {'request': request, 'policy': ticket.policy})
    return {'request': request, 'policy': ticket.policy}


def connect_interrupt(path, switch, request):
    with database(path) as db:
        ticket = get_ticket(db, request)
    if ticket.status == 'connected':
        return {'request': request, 'answer_seq': ticket.answer_seq, 'pause_seq': ticket.pause_seq}, ticket.shift
    if ticket.status == 'cancelled':
        raise Fault('interrupt_cancelled')
    if not ticket.registered:
        _register_leg(path, switch, ticket, {'request': request, 'answer_seq': None, 'pause_seq': None})
    try:
        leg = switch('interrupt_connect', **_leg_payload(ticket))
    except Unavailable:
        raise Accepted({'request': request, 'answer_seq': None, 'pause_seq': None})
    except Fault as error:
        if error.code in ('interrupt_forfeited', 'interrupt_cancelled'):
            with database(path, write=True) as db:
                db.execute("UPDATE interrupt_tickets SET status = 'cancelled', registered = 1 "
                           "WHERE request = ?", (request,))
        raise
    with database(path, write=True) as db:
        db.execute("UPDATE interrupt_tickets SET status = 'connected', registered = 1, "
                   "answer_seq = ?, pause_seq = ? WHERE request = ?",
                   (leg['answer_seq'], leg['pause_seq'], request))
        confirm_first_answer(db, ticket.waiting, leg['answer_seq'])
        drop_dispatch_attempt(db, ticket.waiting)
    return {'request': request, 'answer_seq': leg['answer_seq'], 'pause_seq': leg['pause_seq']}, ticket.shift


def sync_ticket(path, switch, request):
    with database(path) as db:
        ticket = get_ticket(db, request)
    leg = switch('interrupt_state', request=request)
    newly_connected = False
    if leg is None:
        with database(path, write=True) as db:
            current = get_ticket(db, request)
            if current.status == 'offered':
                original = get_call(db, current.original)
                waiting = get_call(db, current.waiting)
                if original.state != 'answered' or waiting.state != 'waiting':
                    db.execute("UPDATE interrupt_tickets SET status = 'cancelled' WHERE request = ?",
                               (request,))
    else:
        with database(path, write=True) as db:
            current = get_ticket(db, request)
            updates = {}
            if not current.registered:
                updates['registered'] = 1
            if leg['state'] == 'cancelled' and current.status != 'cancelled':
                updates['status'] = 'cancelled'
            elif leg['state'] == 'connected':
                if current.status != 'connected':
                    updates['status'] = 'connected'
                    updates['answer_seq'] = leg['answer_seq']
                    updates['pause_seq'] = leg['pause_seq']
                    confirm_first_answer(db, current.waiting, leg['answer_seq'])
                    drop_dispatch_attempt(db, current.waiting)
                    newly_connected = True
                if leg['resume_seq'] is not None and current.resume_seq is None:
                    updates['resume_seq'] = leg['resume_seq']
            if updates:
                assignments = ', '.join(f'{key} = ?' for key in updates)
                db.execute(f'UPDATE interrupt_tickets SET {assignments} WHERE request = ?',
                           (*updates.values(), request))
    with database(path) as db:
        return get_ticket(db, request), newly_connected


def inspect_interrupt(path, switch, request):
    with database(path) as db:
        ticket = get_ticket(db, request)
    newly_connected = False
    try:
        ticket, newly_connected = sync_ticket(path, switch, request)
    except Unavailable:
        if ticket.status == 'offered':
            raise Accepted(ticket_view(ticket))
    return ticket_view(ticket), ticket.shift, newly_connected


def sync_call_tickets(path, switch, call):
    with database(path) as db:
        requests = [row['request'] for row in db.execute(
            "SELECT request FROM interrupt_tickets WHERE (original = ? OR waiting = ?) "
            "AND (status = 'offered' OR (status = 'connected' AND resume_seq IS NULL))", (call, call))]
    newly_connected = False
    for request in requests:
        _, connected = sync_ticket(path, switch, request)
        newly_connected = newly_connected or connected
    return newly_connected
