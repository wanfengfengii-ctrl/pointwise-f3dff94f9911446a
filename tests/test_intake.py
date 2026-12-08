from concurrent.futures import ThreadPoolExecutor

from tests.support import HotlineCase, scenario


class TestIntake(HotlineCase):
    def test_answer_first_call(self):
        self.open_shift()
        seat = self.seat('S1')
        self.clock(2)
        recorded = self.incoming('A', 2)
        events = self.events('answer')
        self.assertEqual(recorded['state'], 'answered')
        self.assertEqual(len(events), 1)
        self.assertEqual((events[0]['at'], events[0]['target']), (2, seat))
        self.assertEqual(recorded['answer_seq'], events[0]['seq'])
        self.assertEqual(self.line('A')['tenure'], seat)
        checks = {'state': recorded['state'], 'answers': len(events), 'at': events[0]['at']}
        expected = {'state': 'answered', 'answers': 1, 'at': 2}
        scenario('v1', {'seconds': [0, 2], 'call': 'A', 'seat': seat}, expected, checks,
                 {'waiting': []}, {'waiting': self.queue()},
                 ['app/intake/dispatch.py', 'app/switch/connections.py'],
                 'One available seat and one call yield one first answer and an empty queue.')
        self.assertEqual(self.queue(), [])

    def test_open_replay(self):
        initial = self.open_shift()
        self.assertEqual(self.open_shift(), initial)
        self.clock(1)
        self.assertEqual(self.fails('id_conflict', 'open', shift='night', at=1), 409)
        self.assertEqual(self.open_shift(), initial)

    def test_busy_preserves_queue(self):
        self.open_shift()
        seat = self.seat('S1')
        self.incoming('A')
        b = self.incoming('B')
        c = self.incoming('C')
        self.assertEqual((b['state'], c['state']), ('waiting', 'waiting'))
        self.assertEqual(self.line('A')['tenure'], seat)
        self.assertEqual(self.queue(), ['B', 'C'])
        self.caller_exit('A')
        self.assertEqual(self.queue(), ['C'])
        self.assertEqual(self.line('B')['tenure'], seat)
        self.caller_exit('B')
        self.assertEqual(self.queue(), [])
        self.assertEqual([event['call'] for event in self.events('answer')], ['A', 'B', 'C'])

    def test_replay_keeps_position(self):
        self.open_shift()
        self.seat('S1')
        self.incoming('A')
        b = self.incoming('B')
        self.incoming('C')
        self.assertEqual(self.incoming('B'), b)
        self.fails('id_conflict', 'incoming', shift='night', call='B', caller='different', at=0)
        self.assertEqual(self.queue(), ['B', 'C'])
        self.caller_exit('A')
        self.caller_exit('B')
        self.assertEqual([event['call'] for event in self.events('answer')], ['A', 'B', 'C'])

    def test_away_seat_not_dispatched(self):
        self.open_shift()
        seat = self.seat('S1')
        self.assertEqual(self.seat('S1', 'away', tenure=seat), seat)
        self.incoming('A')
        self.assertEqual(self.queue(), ['A'])
        self.assertEqual(self.events('answer'), [])
        self.assertEqual(self.seat('S1', 'back', tenure=seat), seat)
        self.assertEqual(self.queue(), [])
        self.assertEqual(self.line('A')['tenure'], seat)

    def test_duty_reuse(self):
        self.open_shift()
        old = self.seat('S1')
        new = self.seat('S1', 'handover', tenure=old, host='Relief')
        self.assertNotEqual(old, new)
        self.assertEqual(self.api('duty_state', tenure=old)['state'], 'off')
        self.assertEqual(self.api('duty_state', tenure=new)['phone'], 'Phone S1')
        self.fails('wrong_tenure', 'duty', shift='night', seat='S1', action='away', tenure=old)
        self.assertEqual(self.api('relief', shift='night'), [{'shift': 'night', 'tenure': old, 'next_tenure': new}])
        self.incoming('A')
        self.assertEqual(self.line('A')['tenure'], new)
        self.caller_exit('A')
        self.seat('S1', 'off', tenure=new)
        self.assertNotIn(self.seat('S1'), (old, new))

    def test_busy_after_selection(self):
        self.open_shift()
        seat = self.seat('S1')
        gate = self.relay.install('answer_call', 'before', hold=True)
        reply_gate = self.relay.install('answer_call', 'after')
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(self.incoming, 'B')
            try:
                self.assertTrue(gate.arrived.wait(3))
                self.assertEqual(gate.value['call'], 'B')
                occupied = self.exchange('answer_call', attempt='independent-answer', shift='other', call='O',
                                         caller='other-caller', tenure=seat, phone='Phone S1')
                self.assertEqual(occupied['status'], 'answered')
            finally:
                self.relay.remove('answer_call', 'before')
            self.assertEqual(future.result(timeout=5)['state'], 'waiting')
        self.assertEqual(reply_gate.value, {'call': 'B', 'status': 'busy', 'seq': None})
        self.relay.remove('answer_call', 'after')
        self.incoming('C')
        self.assertEqual(self.queue(), ['B', 'C'])
        self.assertEqual(self.events('answer'), [])
        self.exchange('exit', shift='other', call='O', registered='other-caller',
                      role='caller', caller='other-caller', action='free-independent')
        self.incoming('B')
        self.assertEqual(self.line('B')['tenure'], seat)
        self.caller_exit('B')
        self.assertEqual([event['call'] for event in self.events('answer')], ['B', 'C'])

    def test_first_answer_reply_lost_then_replayed(self):
        self.open_shift()
        seat = self.seat('S1')
        gate = self.relay.install('answer_call', 'after', drop=True)
        result = self.incoming('A')
        self.assertEqual(result['state'], 'waiting')
        self.assertEqual(gate.value['status'], 'answered')
        original_seq = gate.value['seq']
        self.assertEqual(self.queue(), ['A'])
        self.relay.remove('answer_call', 'after')
        self.restart_desk()
        recovered = self.incoming('A')
        self.assertEqual(recovered['answer_seq'], original_seq)
        self.assertEqual(self.line('A')['tenure'], seat)
        self.assertEqual([event['seq'] for event in self.events('answer')], [original_seq])
        self.assertEqual(self.queue(), [])
