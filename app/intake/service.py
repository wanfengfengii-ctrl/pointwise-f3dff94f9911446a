from dataclasses import asdict
from threading import RLock

from app.core import Fault, JsonHandler, Unavailable, database, http_server, initialize, post
from app.desk import acceptance, consult, interrupt as interrupts, receipts, recovery, transfer
from app.intake import calls, dispatch, queue, shift as shifts
from app.review import closeout, reports
from app.roster import duty, relief, seats


class HotlineHandler(JsonHandler):
    """HTTP entry point for hotline operators and callers."""


class SwitchClient:
    def __init__(self, url):
        self.url = url

    def __call__(self, operation, **payload):
        return post(self.url, operation, **payload)


def initialize_hotline(path):
    initialize(path, shifts.SCHEMA, calls.SCHEMA, queue.SCHEMA, seats.SCHEMA, relief.SCHEMA,
               dispatch.SCHEMA, consult.SCHEMA, transfer.SCHEMA, receipts.SCHEMA, reports.SCHEMA,
               interrupts.SCHEMA)


class HotlineRoutes:
    def __init__(self, path, switch, interrupt_policy='offer'):
        self.path = path
        self.switch = switch
        self.interrupt_policy = interrupt_policy
        self.admission = RLock()

    def _dispatch(self, shift):
        with self.admission:
            try:
                dispatch.dispatch_waiting(self.path, shift, self.switch)
            except Unavailable:
                # The durable head and any dispatched attempt are eligible for resumption.
                return

    def clock(self, at: int | None = None):
        return self.switch('clock', at=at)

    def open(self, shift: str, at: int):
        if at > self.switch('clock')['at']:
            raise Fault('time_in_future')
        with self.admission, database(self.path, write=True) as db:
            return asdict(shifts.open_shift(db, shift, at))

    def duty(self, shift: str, seat: str, action: str, tenure: int | None = None,
             host: str | None = None, phone: str | None = None):
        with self.admission:
            with database(self.path) as db:
                current = duty.validate_duty(db, shift, seat, action, tenure, host, phone)
            if current is not None and action in ('away', 'off', 'handover'):
                dispatch.settle_seat_attempts(self.path, current.tenure, self.switch)
            with database(self.path, write=True) as db:
                result = duty.apply_duty(db, self.switch, shift, seat, action, tenure, host, phone)
            if result.state == 'on':
                self._dispatch(shift)
            return asdict(result)

    def duty_state(self, tenure: int):
        with database(self.path) as db:
            return asdict(duty.get_duty_state(db, tenure))

    def relief(self, shift: str):
        with database(self.path) as db:
            shifts.get_shift(db, shift)
            return [asdict(item) for item in relief.list_relief_records(db, shift)]

    def incoming(self, shift: str, call: str, caller: str, at: int):
        if at > self.switch('clock')['at']:
            raise Fault('time_in_future')
        with self.admission:
            with database(self.path, write=True) as db:
                record = calls.admit_call(db, shift, call, caller, at)
                queue.enqueue(db, record)
            if record.state == 'waiting':
                self._dispatch(shift)
            with database(self.path) as db:
                return asdict(calls.get_call(db, call))

    def waiting(self, shift: str):
        with database(self.path) as db:
            shifts.get_shift(db, shift)
            return [asdict(entry) for entry in queue.list_waiting(db, shift)]

    def call_state(self, call: str):
        with database(self.path) as db:
            recorded = calls.get_call(db, call)
        return {'intake': asdict(recorded), 'connection': self.switch('connection', call=call)}

    def consult(self, call: str, consult: str, target: int):
        with self.admission:
            return asdict(globals_consult(self.path, self.switch, call, consult, target))

    def consult_state(self, consult: str):
        with database(self.path) as db:
            record = read_consultation(db, consult)
        return {'desk': asdict(record), 'actual': self.switch('private_leg', consult=consult)}

    def decision(self, consult: str, target: int, decision: str):
        with self.admission:
            result = acceptance.decide_consultation(self.path, self.switch, consult, target, decision)
            if result.state == 'withdrawn':
                with database(self.path) as db:
                    shift = read_consultation(db, consult).shift
                self._dispatch(shift)
            return asdict(result)

    def transfer(self, call: str, consult: str, request: str):
        # Do not cover the remote handoff with the admission lock. Withdrawal and exit can proceed.
        result = transfer.submit_transfer(self.path, self.switch, call, consult, request)
        if result.status == 'connected':
            with database(self.path) as db:
                shift = calls.get_call(db, call).shift
            self._dispatch(shift)
        return asdict(result)

    def receipt(self, request: str):
        result = recovery.reconcile_transfer(self.path, self.switch, request)
        if result.status == 'connected':
            with database(self.path) as db:
                shift = calls.get_call(db, result.call).shift
            self._dispatch(shift)
        return asdict(result)

    def reconcile(self, shift: str):
        with database(self.path) as db:
            shifts.get_shift(db, shift)
        results = recovery.reconcile_pending_transfers(self.path, self.switch, shift)
        if any(result.status == 'connected' for result in results):
            self._dispatch(shift)
        return [asdict(result) for result in results]

    def exit(self, call: str, action: str, role: str, caller: str | None = None,
             tenure: int | None = None, consult: str | None = None):
        with self.admission:
            with database(self.path) as db:
                record = calls.get_call(db, call)
            result = self.switch('exit', action=action, shift=record.shift, call=call,
                                 registered=record.caller, role=role, caller=caller, tenure=tenure, consult=consult)
            with database(self.path, write=True) as db:
                if result['answer_seq'] is not None:
                    dispatch.confirm_first_answer(db, call, result['answer_seq'])
                    dispatch.drop_dispatch_attempt(db, call)
                if result['effect'] in ('waiting_ended', 'call_ended'):
                    calls.mark_ended(db, call)
                    queue.remove_waiting(db, call)
                    dispatch.drop_dispatch_attempt(db, call)
                if result['closed_consult'] is not None:
                    record_consultation(db, result['closed_consult'], 'withdrawn')
            try:
                newly_connected = interrupts.sync_call_tickets(self.path, self.switch, call)
            except Unavailable:
                newly_connected = False
            if newly_connected or result['effect'] in ('waiting_ended', 'call_ended', 'consult_ended'):
                self._dispatch(record.shift)
            return result

    def interrupt(self, action: str, request: str, original: str | None = None,
                  waiting: str | None = None, tenure: int | None = None, policy: str | None = None):
        if action == 'offer':
            if original is None or waiting is None or tenure is None:
                raise Fault('invalid_interrupt_arguments', 400)
            with self.admission:
                return interrupts.offer_interrupt(self.path, self.switch, self.interrupt_policy,
                                                  request, original, waiting, tenure, policy)
        if action in ('connect', 'inspect'):
            if original is not None or waiting is not None or tenure is not None or policy is not None:
                raise Fault('invalid_interrupt_arguments', 400)
            with self.admission:
                if action == 'connect':
                    result, shift = interrupts.connect_interrupt(self.path, self.switch, request)
                    self._dispatch(shift)
                else:
                    result, shift, newly_connected = interrupts.inspect_interrupt(
                        self.path, self.switch, request)
                    if newly_connected:
                        self._dispatch(shift)
            return result
        raise Fault('invalid_interrupt_arguments', 400)

    def events(self, shift: str):
        with database(self.path) as db:
            shifts.get_shift(db, shift)
        return self.switch('snapshot', shift=shift)['events']

    def close_shift(self, shift: str, request: str):
        with self.admission:
            return asdict(closeout.close_shift(self.path, self.switch, shift, request))

    def report(self, report: str):
        with database(self.path) as db:
            return asdict(reports.get_report(db, report))


globals_consult = consult.start_consultation
read_consultation = consult.get_consultation
record_consultation = consult.record_consultation_state


def serve_hotline(path, switch_url, port=0, interrupt_policy='offer'):
    if interrupt_policy not in interrupts.POLICIES:
        raise ValueError(f'unknown interrupt policy: {interrupt_policy}')
    initialize_hotline(path)
    api = HotlineRoutes(path, SwitchClient(switch_url), interrupt_policy)
    names = ('clock', 'open', 'duty', 'duty_state', 'relief', 'incoming', 'waiting', 'call_state',
             'consult', 'consult_state', 'decision', 'transfer', 'receipt', 'reconcile', 'exit',
             'events', 'close_shift', 'report', 'interrupt')
    return http_server(port, HotlineHandler, {f'/{name}': getattr(api, name) for name in names})
