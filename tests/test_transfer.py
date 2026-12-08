from concurrent.futures import ThreadPoolExecutor

from tests.support import HotlineCase, scenario


class TestTransfer(HotlineCase):
    def two_seats(self):
        self.open_shift()
        original = self.seat('S1')
        self.clock(2)
        self.incoming('A', 2)
        return original, self.seat('S2')

    def test_consult_is_private(self):
        original, target = self.two_seats()
        self.start_consult(target, accept=False)
        result = self.api('consult_state', consult='C1')['actual']
        self.assertEqual(result['listeners'], [original, target])
        self.assertNotIn('caller-A', result['listeners'])
        self.assertEqual(self.line('A')['tenure'], original)
        self.assertEqual(self.exchange('occupied', phone='Phone S2')['kind'], 'private')
        decision = self.api('decision', consult='C1', target=target, decision='accept')
        self.assertEqual(decision['state'], 'accepted')
        self.assertEqual(self.api('consult_state', consult='C1')['actual']['listeners'], [original, target])
        self.assertEqual(self.events('handoff'), [])

    def test_consult_exit_keeps_formal_line(self):
        original, target = self.two_seats()
        self.start_consult(target)
        self.fails('wrong_participant', 'exit', call='A', action='wrong', role='consult', tenure=999, consult='C1')
        params = dict(call='A', action='CX', role='consult', tenure=target, consult='C1')
        exit_result = self.api('exit', **params)
        self.assertEqual(exit_result['effect'], 'consult_ended')
        self.assertEqual(self.api('exit', **params), exit_result)
        self.assertEqual(self.line('A')['tenure'], original)
        self.assertEqual(self.api('consult_state', consult='C1')['actual']['listeners'], [])
        self.assertIsNone(self.exchange('occupied', phone='Phone S2'))
        self.caller_exit('A')
        self.assertEqual(len(self.seal()['intervals']), 1)

    def test_withdraw_before_transfer(self):
        original, target = self.two_seats()
        self.start_consult(target, accept=False)
        self.fails('wrong_participant', 'decision', consult='C1', target=original, decision='accept')
        self.assertEqual(self.api('decision', consult='C1', target=target, decision='withdraw')['state'], 'withdrawn')
        self.assertEqual(self.settle()['status'], 'rejected')
        self.assertEqual(self.line('A')['tenure'], original)
        self.assertIsNone(self.exchange('occupied', phone='Phone S2'))

    def test_withdraw_prior_acceptance(self):
        original, target = self.two_seats()
        self.start_consult(target)
        self.api('decision', consult='C1', target=target, decision='withdraw')
        self.assertEqual(self.settle()['reason'], 'commitment_unavailable')
        self.assertEqual(self.api('receipt', request='R1')['status'], 'rejected')
        self.assertEqual(self.line('A')['tenure'], original)
        self.assertFalse(self.events('handoff'))

    def test_orderly_transfer(self):
        original, target = self.two_seats()
        self.start_consult(target)
        self.clock(5)
        result = self.settle()
        self.assertEqual(result['status'], 'connected')
        self.assertEqual(self.api('receipt', request='R1'), result)
        self.assertEqual(self.settle(), result)
        self.assertEqual(self.line('A')['tenure'], target)
        self.assertEqual((result['source'], result['target']), (original, target))
        self.assertIsNone(self.exchange('occupied', phone='Phone S1'))
        self.assertEqual(self.api('consult_state', consult='C1')['actual']['listeners'], [])
        event, = self.events('handoff')
        self.assertEqual((event['call'], event['consult'], event['seq']), ('A', 'C1', result['seq']))

    def test_request_conflict(self):
        _, target = self.two_seats()
        self.start_consult(target)
        self.settle()
        self.fails('id_conflict', 'transfer', request='R1', call='A', consult='other')
        self.fails('id_conflict', 'transfer', request='R1', call='B', consult='C1')
        self.assertEqual(self.fails('unknown_request', 'receipt', request='unknown'), 404)

    def test_consumed_cannot_withdraw(self):
        _, target = self.two_seats()
        self.start_consult(target)
        result = self.settle()
        self.fails('consult_inactive', 'decision', consult='C1', target=target, decision='withdraw')
        self.assertEqual(self.api('consult_state', consult='C1')['desk']['seq'], result['seq'])

    def test_reopen_after_lost_reply(self):
        _, target = self.two_seats()
        self.start_consult(target)
        self.clock(5)
        lost = self.relay.install('handoff', 'after', drop=True)
        self.relay.install('handoff_outcome', 'before', drop=True)
        self.assertEqual(self.settle()['status'], 'pending')
        self.assertEqual(lost.value['status'], 'connected')
        pending = self.api('receipt', request='R1')
        self.assertEqual((pending['status'], pending['seq']), ('pending', None))
        self.assertEqual(self.line('A')['tenure'], target)
        self.restart_desk()
        self.assertEqual(self.api('receipt', request='R1'), pending)
        self.relay.remove('handoff_outcome', 'before')
        self.relay.remove('handoff', 'after')
        self.assertEqual(self.api('reconcile', shift='night'), [lost.value])
        settled = self.api('receipt', request='R1')
        self.assertEqual(settled, lost.value)
        self.assertEqual(self.settle(), settled)
        seqs = [event['seq'] for event in self.events('handoff')]
        self.assertEqual(seqs, [settled['seq']])
        scenario('v6', {'call': 'A', 'consult': 'C1', 'request': 'R1', 'reply': 'dropped'},
                 {'status': 'pending', 'seq': None}, {'status': pending['status'], 'seq': pending['seq']},
                 {'receipt_seq': lost.value['seq'], 'events': 1},
                 {'receipt_seq': settled['seq'], 'events': len(seqs)},
                 ['app/desk/recovery.py', 'app/switch/handoff.py'],
                 'Compare recovery to the actual switch response captured before it was dropped.')

    def test_redelivery_after_request_lost(self):
        original, target = self.two_seats()
        self.start_consult(target)
        self.relay.install('handoff', 'before', drop=True)
        self.assertEqual(self.settle()['status'], 'pending')
        self.assertEqual(self.api('receipt', request='R1')['status'], 'pending')
        self.assertEqual(self.line('A')['tenure'], original)
        self.assertFalse(self.events('handoff'))
        self.restart_desk()
        self.relay.remove('handoff', 'before')
        outcome = self.settle()
        self.assertEqual(outcome['status'], 'connected')
        self.assertEqual(self.line('A')['tenure'], target)
        self.assertEqual([event['seq'] for event in self.events('handoff')], [outcome['seq']])

    def test_pending_handoff_keeps_exact_consultation(self):
        self.open_shift()
        first = self.seat('S1')
        second = self.seat('S2')
        target = self.seat('S3')
        self.incoming('A')
        self.incoming('B')
        self.start_consult(target)
        gate = self.relay.install('handoff', 'before', hold=True)
        with ThreadPoolExecutor(max_workers=1) as pool:
            held = pool.submit(self.settle)
            try:
                self.assertTrue(gate.arrived.wait(3))
                self.assertEqual(self.api('receipt', request='R1')['status'], 'pending')
                self.api('decision', consult='C1', target=target, decision='withdraw')
                self.start_consult(target, call='B', consult='C2')
            finally:
                self.relay.remove('handoff', 'before')
            outcome = held.result(timeout=5)
        self.assertEqual((outcome['consult'], outcome['status'], outcome['seq']), ('C1', 'rejected', None))
        self.assertEqual((self.line('A')['tenure'], self.line('B')['tenure']), (first, second))
        private = self.api('consult_state', consult='C2')['actual']
        self.assertEqual((private['state'], private['listeners']), ('accepted', [second, target]))
        self.assertEqual(self.events('handoff'), [])
        self.assertEqual(self.settle(), outcome)

    def test_reopened_consult_for_same_call_cannot_replace_old_one(self):
        original, target = self.two_seats()
        self.start_consult(target)
        gate = self.relay.install('handoff', 'before', hold=True)
        with ThreadPoolExecutor(max_workers=1) as pool:
            held = pool.submit(self.settle)
            try:
                self.assertTrue(gate.arrived.wait(3))
                self.api('decision', consult='C1', target=target, decision='withdraw')
                self.start_consult(target, consult='C2')
            finally:
                self.relay.remove('handoff', 'before')
            self.assertEqual(held.result(timeout=5)['status'], 'rejected')
        self.assertEqual(self.line('A')['tenure'], original)
        replacement = self.settle(request='R2', consult='C2')
        self.assertEqual(replacement['status'], 'connected')
        self.assertEqual([event['consult'] for event in self.events('handoff')], ['C2'])

    def test_old_participation_exit_after_actual_handoff(self):
        original, target = self.two_seats()
        self.start_consult(target)
        self.clock(5)
        lost = self.relay.install('handoff', 'after', drop=True)
        self.relay.install('handoff_outcome', 'before', drop=True)
        self.assertEqual(self.settle()['status'], 'pending')
        self.assertEqual(self.api('receipt', request='R1')['status'], 'pending')
        self.clock(6)
        params = dict(call='A', action='old-host', role='host', tenure=original)
        original_exit = self.api('exit', **params)
        self.assertEqual(original_exit['effect'], 'participation_ended')
        self.assertEqual(self.line('A')['tenure'], target)
        self.restart_desk()
        self.relay.remove('handoff_outcome', 'before')
        self.relay.remove('handoff', 'after')
        self.assertEqual(self.api('receipt', request='R1'), lost.value)
        self.assertEqual(self.settle(), lost.value)
        self.assertEqual(self.api('exit', **params), original_exit)
        self.clock(9)
        ended = self.caller_exit('A')
        self.assertEqual(ended['effect'], 'call_ended')
        self.assertEqual(self.line('A')['state'], 'ended')
        self.assertIsNone(self.exchange('occupied', phone='Phone S2'))
        self.assertEqual([event['seq'] for event in self.events('handoff')], [lost.value['seq']])
        report = self.seal()
        self.assertEqual([item['seconds'] for item in report['intervals']], [3, 4])
        self.assertEqual(report['intervals'][1]['end_seq'], ended['seq'])
        self.assertEqual(self.api('report', report=report['report']), report)
