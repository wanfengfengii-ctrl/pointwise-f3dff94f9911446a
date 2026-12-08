from app.__main__ import running
from app.switch.service import serve_switch
from tests.support import HotlineCase


class TestInterrupt(HotlineCase):
    def waiting_pair(self):
        self.open_shift()
        tenure = self.seat('P')
        self.clock(2)
        first = self.incoming('A', 2)
        self.clock(5)
        waiting = self.incoming('B', 5)
        self.assertEqual(waiting['state'], 'waiting')
        self.assertEqual(self.queue(), ['B'])
        return tenure, first['answer_seq']

    def offer(self, request='I1', original='A', waiting='B', tenure=None, **extra):
        return self.api('interrupt', action='offer', request=request, original=original,
                        waiting=waiting, tenure=tenure, **extra)

    def connect(self, request='I1'):
        return self.api('interrupt', action='connect', request=request)

    def inspect(self, request='I1'):
        return self.api('interrupt', action='inspect', request=request)

    def test_borrowed_line_resume_after_desk_stop(self):
        tenure, first = self.waiting_pair()
        self.assertEqual(self.offer(tenure=tenure), {'request': 'I1', 'policy': 'offer'})
        view = self.inspect()
        self.assertEqual((view['status'], view['committed']), ('offered', True))
        connected = self.connect()
        answer_seq, pause_seq = connected['answer_seq'], connected['pause_seq']
        self.assertLess(first, answer_seq)
        self.assertLess(answer_seq, pause_seq)
        self.assertEqual(self.line('A')['answer_seq'], first)
        self.assertEqual(self.line('A')['state'], 'paused')
        self.assertEqual(self.line('B')['tenure'], tenure)
        self.assertEqual(self.exchange('occupied', phone='Phone P'), {'kind': 'formal', 'call': 'B', 'tenure': tenure})
        self.assertEqual(self.queue(), [])
        self.stop_desk()
        self.exchange('clock', at=7)
        outcome = self.exchange('exit', action='end-B', shift='night', call='B',
                                registered='caller-B', role='caller', caller='caller-B')
        self.assertEqual(outcome['effect'], 'call_ended')
        self.assertEqual(self.exchange('connection', call='A')['state'], 'live')
        self.start_desk()
        replayed = self.caller_exit('B')
        self.assertEqual((replayed['effect'], replayed['seq']), ('call_ended', outcome['seq']))
        view = self.inspect()
        self.assertEqual((view['status'], view['committed']), ('connected', True))
        self.assertEqual((view['answer_seq'], view['pause_seq']), (answer_seq, pause_seq))
        self.assertEqual(view['resume_seq'], outcome['seq'] + 1)
        self.clock(9)
        ended = self.caller_exit('A')
        report = self.seal()
        self.assertEqual(report['totals'], {'calls': 2, 'intervals': 3, 'seconds': 7})
        segments = [(item['call'], item['start_at'], item['end_at']) for item in report['intervals']]
        self.assertEqual(segments, [('A', 2, 5), ('B', 5, 7), ('A', 7, 9)])
        first_a, borrowed, resumed = report['intervals']
        self.assertEqual((first_a['start_seq'], first_a['end_seq']), (first, pause_seq))
        self.assertEqual((borrowed['start_seq'], borrowed['end_seq']), (answer_seq, outcome['seq']))
        self.assertEqual((resumed['start_seq'], resumed['end_seq']), (view['resume_seq'], ended['seq']))
        kinds = [event['kind'] for event in self.events()]
        self.assertEqual(kinds, ['answer', 'answer', 'pause', 'end', 'resume', 'end'])
        self.assertEqual(self.inspect(), view)
        self.assertEqual(self.api('report', report=report['report']), report)

    def test_original_hangs_up_first_during_borrow(self):
        tenure, first = self.waiting_pair()
        self.offer(tenure=tenure)
        connected = self.connect()
        self.clock(6)
        self.caller_exit('A')
        self.assertEqual(self.line('A')['state'], 'ended')
        self.assertEqual(self.line('B')['state'], 'live')
        self.clock(8)
        self.caller_exit('B')
        view = self.inspect()
        self.assertEqual(view['status'], 'connected')
        self.assertIsNone(view['resume_seq'])
        report = self.seal()
        self.assertEqual(report['totals'], {'calls': 2, 'intervals': 2, 'seconds': 6})
        segments = [(item['call'], item['start_at'], item['end_at']) for item in report['intervals']]
        self.assertEqual(segments, [('A', 2, 5), ('B', 5, 8)])

    def test_offer_policy_blocks_other_seat(self):
        tenure, first = self.waiting_pair()
        self.offer(tenure=tenure)
        other = self.seat('Q')
        self.assertEqual(self.queue(), ['B'])
        self.assertIsNone(self.line('B'))
        reply = self.exchange('answer_call', attempt='direct:1', shift='night', call='B',
                              caller='caller-B', tenure=other, phone='Phone Q')
        self.assertEqual(reply, {'call': 'B', 'status': 'busy', 'seq': None})
        self.connect()
        self.assertEqual(self.line('B')['tenure'], tenure)
        self.assertEqual(self.line('A')['state'], 'paused')
        self.clock(7)
        self.caller_exit('B')
        self.clock(9)
        self.caller_exit('A')
        self.assertEqual(self.seal()['totals'], {'calls': 2, 'intervals': 3, 'seconds': 7})

    def test_connect_policy_forfeits_when_other_seat_answers(self):
        tenure, first = self.waiting_pair()
        self.assertEqual(self.offer(tenure=tenure, policy='connect'),
                         {'request': 'I1', 'policy': 'connect'})
        view = self.inspect()
        self.assertEqual((view['status'], view['committed']), ('offered', False))
        other = self.seat('Q')
        self.assertEqual(self.line('B')['tenure'], other)
        self.assertEqual(self.queue(), [])
        self.assertEqual(self.fails('interrupt_forfeited', 'interrupt', action='connect', request='I1'), 409)
        view = self.inspect()
        self.assertEqual((view['status'], view['committed']), ('cancelled', False))
        self.assertIsNone(view['answer_seq'])
        self.assertEqual(self.line('A')['state'], 'live')
        self.assertEqual(self.events('pause'), [])
        self.clock(7)
        self.caller_exit('B')
        self.clock(9)
        self.caller_exit('A')
        report = self.seal()
        self.assertEqual(report['totals'], {'calls': 2, 'intervals': 2, 'seconds': 9})
        segments = [(item['call'], item['start_at'], item['end_at']) for item in report['intervals']]
        self.assertEqual(segments, [('B', 5, 7), ('A', 2, 9)])

    def test_waiting_hangup_cancels_offered_interrupt(self):
        tenure, _ = self.waiting_pair()
        self.offer(tenure=tenure)
        self.caller_exit('B')
        view = self.inspect()
        self.assertEqual((view['status'], view['committed']), ('cancelled', False))
        self.assertEqual(self.fails('interrupt_cancelled', 'interrupt', action='connect', request='I1'), 409)
        self.assertEqual(self.line('A')['state'], 'live')
        self.clock(9)
        self.caller_exit('A')
        self.assertEqual(self.seal()['totals'], {'calls': 1, 'intervals': 1, 'seconds': 7})

    def test_original_hangup_cancels_offered_interrupt(self):
        tenure, _ = self.waiting_pair()
        self.offer(tenure=tenure)
        self.caller_exit('A')
        view = self.inspect()
        self.assertEqual((view['status'], view['committed']), ('cancelled', False))
        self.assertEqual(self.line('B')['tenure'], tenure)
        self.caller_exit('B')
        report = self.seal()
        segments = [(item['call'], item['start_at'], item['end_at']) for item in report['intervals']]
        self.assertEqual(segments, [('A', 2, 5), ('B', 5, 5)])

    def test_unknown_conflict_and_limit(self):
        tenure, _ = self.waiting_pair()
        self.assertEqual(self.fails('unknown_request', 'interrupt', action='inspect', request='nope'), 404)
        self.assertEqual(self.fails('unknown_request', 'interrupt', action='connect', request='nope'), 404)
        self.offer(tenure=tenure)
        self.assertEqual(self.offer(tenure=tenure), {'request': 'I1', 'policy': 'offer'})
        self.fails('id_conflict', 'interrupt', action='offer', request='I1',
                   original='A', waiting='B', tenure=tenure + 1)
        self.fails('id_conflict', 'interrupt', action='offer', request='I1',
                   original='B', waiting='A', tenure=tenure)
        self.fails('id_conflict', 'interrupt', action='offer', request='I1',
                   original='A', waiting='B', tenure=tenure, policy='connect')
        self.fails('interrupt_limit', 'interrupt', action='offer', request='I2',
                   original='A', waiting='B', tenure=tenure)
        self.assertEqual(self.fails('invalid_interrupt_arguments', 'interrupt', action='offer', request='I3'), 400)
        self.assertEqual(self.fails('invalid_interrupt_arguments', 'interrupt', action='peek', request='I3'), 400)
        self.assertEqual(self.fails('invalid_policy', 'interrupt', action='offer', request='I3',
                                    original='A', waiting='B', tenure=tenure, policy='later'), 400)

    def test_offer_validation(self):
        tenure, _ = self.waiting_pair()
        self.incoming('C', 5)
        self.fails('not_queue_head', 'interrupt', action='offer', request='I1',
                   original='A', waiting='C', tenure=tenure)
        self.fails('no_original_line', 'interrupt', action='offer', request='I1',
                   original='B', waiting='C', tenure=tenure)
        self.assertEqual(self.fails('unknown_call', 'interrupt', action='offer', request='I1',
                                    original='A', waiting='ZZ', tenure=tenure), 404)
        self.assertEqual(self.fails('unknown_tenure', 'interrupt', action='offer', request='I1',
                                    original='A', waiting='B', tenure=999), 404)
        self.open_shift('day')
        other_shift = self.seat('Q', shift='day')
        self.fails('wrong_tenure', 'interrupt', action='offer', request='I1',
                   original='A', waiting='B', tenure=other_shift)

    def test_consult_blocks_offer(self):
        self.open_shift()
        tenure = self.seat('P')
        self.clock(2)
        self.incoming('A', 2)
        target = self.seat('Q')
        self.start_consult(target)
        self.clock(5)
        self.incoming('B', 5)
        self.assertEqual(self.queue(), ['B'])
        self.fails('consult_in_progress', 'interrupt', action='offer', request='I1',
                   original='A', waiting='B', tenure=tenure)
        self.api('decision', consult='C1', target=target, decision='withdraw')
        self.assertEqual(self.line('B')['tenure'], target)
        self.clock(7)
        self.caller_exit('B')
        self.clock(9)
        self.caller_exit('A')
        self.assertEqual(self.seal()['totals'], {'calls': 2, 'intervals': 2, 'seconds': 9})

    def test_pause_blocks_consult_until_resume(self):
        tenure, _ = self.waiting_pair()
        self.offer(tenure=tenure)
        self.connect()
        target = self.seat('Q')
        self.fails('interrupt_hold', 'consult', call='A', consult='C2', target=target)
        self.fails('interrupt_hold', 'consult', call='B', consult='C3', target=target)
        self.clock(7)
        self.caller_exit('B')
        resumed = self.api('consult', call='A', consult='C4', target=target)
        self.assertEqual(resumed['state'], 'offered')
        self.clock(9)
        ended = self.caller_exit('A')
        self.assertEqual(ended['closed_consult'], 'C4')
        self.assertEqual(self.seal()['totals'], {'calls': 2, 'intervals': 3, 'seconds': 7})

    def test_connect_reply_lost_then_reclaimed(self):
        tenure, first = self.waiting_pair()
        self.offer(tenure=tenure)
        gate = self.relay.install('interrupt_connect', 'after', drop=True)
        pending = self.connect()
        self.assertEqual(pending, {'request': 'I1', 'answer_seq': None, 'pause_seq': None})
        self.assertEqual(gate.value['state'], 'connected')
        self.relay.remove('interrupt_connect', 'after')
        self.restart_desk()
        reclaimed = self.connect()
        self.assertEqual(reclaimed, {'request': 'I1', 'answer_seq': gate.value['answer_seq'],
                                     'pause_seq': gate.value['pause_seq']})
        view = self.inspect()
        self.assertEqual((view['status'], view['answer_seq']), ('connected', reclaimed['answer_seq']))
        self.assertEqual(self.line('B')['tenure'], tenure)
        self.assertEqual(self.queue(), [])
        self.clock(7)
        self.caller_exit('B')
        self.clock(9)
        self.caller_exit('A')
        self.assertEqual(self.seal()['totals'], {'calls': 2, 'intervals': 3, 'seconds': 7})

    def test_restart_preserves_offered_ticket(self):
        tenure, _ = self.waiting_pair()
        self.offer(tenure=tenure)
        self.restart_desk()
        view = self.inspect()
        self.assertEqual((view['status'], view['committed']), ('offered', True))
        self.assertEqual(self.offer(tenure=tenure), {'request': 'I1', 'policy': 'offer'})
        connected = self.connect()
        self.assertIsNotNone(connected['answer_seq'])
        self.clock(7)
        self.caller_exit('B')
        self.clock(9)
        self.caller_exit('A')
        self.assertEqual(self.seal()['totals'], {'calls': 2, 'intervals': 3, 'seconds': 7})

    def test_full_reopen_continues_connect(self):
        tenure, first = self.waiting_pair()
        self.offer(tenure=tenure)
        self.stop_desk()
        with running(serve_switch(self.switch_path)) as reopened_switch:
            self.relay.switch_url = reopened_switch
            self.start_desk()
            try:
                view = self.inspect()
                self.assertEqual((view['status'], view['committed']), ('offered', True))
                connected = self.connect()
                self.assertEqual(self.line('A')['state'], 'paused')
                self.clock(7)
                self.caller_exit('B')
                self.assertEqual(self.inspect()['resume_seq'], connected['pause_seq'] + 2)
                self.clock(9)
                self.caller_exit('A')
                self.assertEqual(self.seal()['totals'], {'calls': 2, 'intervals': 3, 'seconds': 7})
            finally:
                self.stop_desk()

    def test_switch_handles_both_exits_while_desk_down(self):
        tenure, first = self.waiting_pair()
        self.offer(tenure=tenure)
        connected = self.connect()
        self.stop_desk()
        self.exchange('clock', at=7)
        ended_b = self.exchange('exit', action='end-B', shift='night', call='B',
                                registered='caller-B', role='caller', caller='caller-B')
        self.assertEqual(ended_b['effect'], 'call_ended')
        self.exchange('clock', at=8)
        ended_a = self.exchange('exit', action='end-A', shift='night', call='A',
                                registered='caller-A', role='caller', caller='caller-A')
        self.assertEqual(ended_a['effect'], 'call_ended')
        self.start_desk()
        self.assertEqual(self.caller_exit('B')['seq'], ended_b['seq'])
        self.assertEqual(self.caller_exit('A')['seq'], ended_a['seq'])
        view = self.inspect()
        self.assertEqual(view['status'], 'connected')
        self.assertEqual(view['resume_seq'], ended_b['seq'] + 1)
        report = self.seal()
        self.assertEqual(report['totals'], {'calls': 2, 'intervals': 3, 'seconds': 6})
        segments = [(item['call'], item['start_at'], item['end_at']) for item in report['intervals']]
        self.assertEqual(segments, [('A', 2, 5), ('B', 5, 7), ('A', 7, 8)])
