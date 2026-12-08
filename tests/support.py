import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock

from app.__main__ import running
from app.core import Fault, JsonHandler, Unavailable, dump, http_server, post
from app.intake.service import serve_hotline
from app.switch.service import serve_switch


class Gate:
    def __init__(self, *, hold=False, drop=False):
        self.hold = hold
        self.drop = drop
        self.arrived = Event()
        self.release = Event()
        self.value = None

    def pass_message(self, value):
        self.value = value
        self.arrived.set()
        if self.hold and not self.release.wait(6):
            raise RuntimeError('HTTP relay gate was not released')
        return not self.drop


class RelayHandler(JsonHandler):
    def do_POST(self):
        relay = self.server.relay
        route = self.path.removeprefix('/')
        try:
            payload = self.read_body()
            gate = relay.get(route, 'before')
            if gate is not None and not gate.pass_message(payload):
                self.close_connection = True
                return
            response = post(relay.switch_url, route, **payload)
            status = 200
        except Fault as error:
            status, response = error.status, {'error': error.code}
        except Unavailable:
            status, response = 503, {'error': 'switch_unavailable'}
        gate = relay.get(route, 'after')
        if gate is not None and not gate.pass_message(response):
            self.close_connection = True
            return
        self.send_body(status, response)


class Relay:
    def __init__(self, switch_url):
        self.switch_url = switch_url
        self.lock = Lock()
        self.gates = {}
        self.server = http_server(0, RelayHandler, {})
        self.server.relay = self

    def install(self, route, phase, **options):
        gate = Gate(**options)
        with self.lock:
            self.gates[(route, phase)] = gate
        return gate

    def remove(self, route, phase):
        with self.lock:
            gate = self.gates.pop((route, phase))
        gate.release.set()

    def get(self, route, phase):
        with self.lock:
            return self.gates.get((route, phase))


class HotlineCase(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix='hotline-test-')
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.desk_path = root / 'hotline.sqlite3'
        self.switch_path = root / 'switch.sqlite3'
        self.switch_url = self.enterContext(running(serve_switch(self.switch_path)))
        self.relay = Relay(self.switch_url)
        self.relay_url = self.enterContext(running(self.relay.server))
        self.desk_context = None
        self.addCleanup(self.stop_desk)
        self.start_desk()

    def start_desk(self):
        self.desk_context = running(serve_hotline(self.desk_path, self.relay_url))
        self.url = self.desk_context.__enter__()

    def stop_desk(self):
        if self.desk_context is not None:
            self.desk_context.__exit__(None, None, None)
            self.desk_context = None

    def restart_desk(self):
        self.stop_desk()
        self.start_desk()

    def api(self, route, **payload):
        return post(self.url, route, **payload)

    def exchange(self, route, **payload):
        return post(self.switch_url, route, **payload)

    def fails(self, code, route, **payload):
        with self.assertRaises(Fault) as raised:
            self.api(route, **payload)
        self.assertEqual(raised.exception.code, code)
        return raised.exception.status

    def open_shift(self, shift='night', at=0):
        return self.api('open', shift=shift, at=at)

    def clock(self, at):
        return self.api('clock', at=at)

    def seat(self, name, action='on', shift='night', **options):
        if action == 'on':
            options = {'host': f'Host {name}', 'phone': f'Phone {name}', **options}
        return self.api('duty', shift=shift, seat=name, action=action, **options)['tenure']

    def incoming(self, call, at=0, shift='night'):
        return self.api('incoming', shift=shift, call=call, caller=f'caller-{call}', at=at)

    def caller_exit(self, call, action=None):
        return self.api('exit', call=call, action=action or f'end-{call}', role='caller', caller=f'caller-{call}')

    def queue(self, shift='night'):
        return [entry['call'] for entry in self.api('waiting', shift=shift)]

    def events(self, kind=None, shift='night'):
        events = self.api('events', shift=shift)
        return [event for event in events if kind is None or event['kind'] == kind]

    def line(self, call):
        return self.api('call_state', call=call)['connection']

    def start_consult(self, target, call='A', consult='C1', accept=True):
        self.api('consult', call=call, consult=consult, target=target)
        if accept:
            return self.api('decision', consult=consult, target=target, decision='accept')
        return None

    def settle(self, request='R1', call='A', consult='C1'):
        return self.api('transfer', call=call, consult=consult, request=request)

    def seal(self, shift='night', request='close'):
        return self.api('close_shift', shift=shift, request=request)


def scenario(case_id, input_data, expected, actual, downstream_expected, downstream_actual, paths, oracle):
    print('POINTWISE_SCENARIO ' + dump({
        'case_id': case_id, 'input': input_data, 'expected': expected, 'actual': actual,
        'downstream_expected': downstream_expected, 'downstream_actual': downstream_actual,
        'code_paths': paths, 'oracle': oracle,
    }))
