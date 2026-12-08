from app.core import database, lookup
from app.intake.calls import get_call, mark_answered, mark_ended
from app.intake.queue import peek_waiting, remove_waiting
from app.roster.availability import list_answer_candidates

SCHEMA = '''
CREATE TABLE IF NOT EXISTS dispatch_attempts (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, call TEXT UNIQUE NOT NULL REFERENCES calls(call),
    tenure INTEGER NOT NULL REFERENCES tenures(tenure), phone TEXT NOT NULL
);
'''


def confirm_first_answer(db, call, seq):
    mark_answered(db, call, seq)
    remove_waiting(db, call)


def drop_dispatch_attempt(db, call):
    db.execute('DELETE FROM dispatch_attempts WHERE call = ?', (call,))


def _deliver(path, switch, call, attempt):
    result = switch('answer_call', attempt=f"dispatch:{attempt['seq']}", call=call.call,
                    shift=call.shift, caller=call.caller, tenure=attempt['tenure'], phone=attempt['phone'])
    with database(path, write=True) as db:
        if result['status'] == 'answered':
            confirm_first_answer(db, call.call, result['seq'])
        elif result['status'] == 'ended':
            if result['seq'] is not None:
                mark_answered(db, call.call, result['seq'])
            mark_ended(db, call.call)
            remove_waiting(db, call.call)
        drop_dispatch_attempt(db, call.call)
    return result['status']


def dispatch_waiting(path, shift, switch):
    tried = set()
    while True:
        with database(path) as db:
            entry = peek_waiting(db, shift)
            if entry is None:
                return
            call = get_call(db, entry.call)
            attempt = lookup(db, 'SELECT * FROM dispatch_attempts WHERE call = ?', call.call)
            candidate = None if attempt is not None else next(list_answer_candidates(db, shift, switch, tried), None)
        if attempt is None:
            if candidate is None:
                return
            with database(path, write=True) as db:
                db.execute('INSERT INTO dispatch_attempts (call, tenure, phone) VALUES (?, ?, ?)',
                           (call.call, candidate.tenure, candidate.phone))
                attempt = lookup(db, 'SELECT * FROM dispatch_attempts WHERE call = ?', call.call)
        if _deliver(path, switch, call, attempt) == 'busy':
            tried.add(attempt['tenure'])
        else:
            tried.clear()


def settle_seat_attempts(path, tenure, switch):
    with database(path) as db:
        attempts = [(get_call(db, row['call']), row) for row in db.execute(
            'SELECT * FROM dispatch_attempts WHERE tenure = ? ORDER BY seq', (tenure,))]
    for call, attempt in attempts:
        _deliver(path, switch, call, attempt)
