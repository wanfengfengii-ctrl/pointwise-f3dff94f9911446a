from dataclasses import asdict

from app.core import JsonHandler, database, http_server, initialize
from app.switch import connections, consult_audio, disconnect, events, handoff, interrupt


class SwitchHandler(JsonHandler):
    """HTTP entry point for authoritative switch operations."""


def initialize_switch(path):
    initialize(path, events.SCHEMA, connections.SCHEMA, consult_audio.SCHEMA, handoff.SCHEMA,
               interrupt.SCHEMA, disconnect.SCHEMA)


def describe_leg(leg):
    return {**asdict(leg), 'listeners': consult_audio.consult_listeners(leg)} if leg is not None else None


class SwitchRoutes:
    def __init__(self, path):
        self.path = path

    def clock(self, at: int | None = None):
        with database(self.path, write=at is not None) as db:
            return {'at': events.now(db) if at is None else events.set_clock(db, at)}

    def answer_call(self, attempt: str, shift: str, call: str, caller: str, tenure: int, phone: str):
        with database(self.path, write=True) as db:
            return connections.answer_call(db, attempt, shift, call, caller, tenure, phone)

    def connection(self, call: str):
        with database(self.path) as db:
            line = connections.get_connection(db, call)
            return asdict(line) if line is not None else None

    def occupied(self, phone: str):
        with database(self.path) as db:
            return connections.get_seat_occupancy(db, phone)

    def open_private(self, consult: str, shift: str, call: str, source: int, target: int, phone: str):
        with database(self.path, write=True) as db:
            return describe_leg(consult_audio.open_private_leg(db, consult, shift, call, source, target, phone))

    def private_decision(self, consult: str, target: int, decision: str):
        with database(self.path, write=True) as db:
            return describe_leg(consult_audio.set_private_decision(db, consult, target, decision))

    def private_leg(self, consult: str):
        with database(self.path) as db:
            return describe_leg(consult_audio.get_private_leg(db, consult))

    def handoff(self, request: str, shift: str, call: str, consult: str, source: int, target: int, phone: str):
        with database(self.path, write=True) as db:
            return asdict(handoff.connect_handoff(db, request, shift, call, consult, source, target, phone))

    def handoff_outcome(self, request: str):
        with database(self.path) as db:
            result = handoff.get_handoff_outcome(db, request)
            return asdict(result) if result is not None else None

    def exit(self, action: str, shift: str, call: str, registered: str, role: str,
             caller: str | None = None, tenure: int | None = None, consult: str | None = None):
        with database(self.path, write=True) as db:
            return asdict(disconnect.exit_participant(db, action, shift, call, registered, role, caller, tenure, consult))

    def exit_outcome(self, action: str):
        with database(self.path) as db:
            result = disconnect.get_exit_outcome(db, action)
            return asdict(result) if result is not None else None

    def interrupt_offer(self, request: str, shift: str, original: str, waiting: str, caller: str,
                        tenure: int, phone: str, policy: str):
        with database(self.path, write=True) as db:
            leg = interrupt.offer_leg(db, request, shift, original, waiting, caller, tenure, phone, policy)
            return interrupt.describe_leg(leg)

    def interrupt_connect(self, request: str, shift: str, original: str, waiting: str, caller: str,
                          tenure: int, phone: str, policy: str):
        with database(self.path, write=True) as db:
            leg = interrupt.connect_leg(db, request, shift, original, waiting, caller, tenure, phone, policy)
            return interrupt.describe_leg(leg)

    def interrupt_state(self, request: str):
        with database(self.path) as db:
            return interrupt.describe_leg(interrupt.get_leg(db, request))

    def interrupt_call(self, call: str):
        with database(self.path) as db:
            return interrupt.describe_leg(interrupt.leg_for_call(db, call))

    def snapshot(self, shift: str):
        with database(self.path) as db:
            return {'active': [asdict(line) for line in connections.list_active_calls(db, shift)],
                    'events': [asdict(event) for event in events.read_shift_events(db, shift)]}


def serve_switch(path, port=0):
    initialize_switch(path)
    api = SwitchRoutes(path)
    names = ('clock', 'answer_call', 'connection', 'occupied', 'open_private', 'private_decision',
             'private_leg', 'handoff', 'handoff_outcome', 'exit', 'exit_outcome',
             'interrupt_offer', 'interrupt_connect', 'interrupt_state', 'interrupt_call', 'snapshot')
    return http_server(port, SwitchHandler, {f'/{name}': getattr(api, name) for name in names})
