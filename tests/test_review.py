import unittest

from app.core import Fault
from app.review.timeline import build_host_intervals
from app.switch.events import SwitchEvent
from tests.support import HotlineCase, scenario


class TestReview(HotlineCase):
    def transfer_then_end(self, same_second=False):
        self.open_shift()
        source = self.seat('S1')
        self.clock(2)
        call = self.incoming('A', 2)
        target = self.seat('S2')
        self.start_consult(target)
        if not same_second:
            self.clock(5)
        handoff = self.settle()
        if not same_second:
            self.clock(9)
        ended = self.caller_exit('A')
        return call, source, target, handoff, ended

    def test_report_uses_connection_events(self):
        call, source, target, transfer, ended = self.transfer_then_end()
        report = self.seal()
        first, second = report['intervals']
        expected = [[source, 2, 5, 3], [target, 5, 9, 4]]
        keys = ('host_tenure', 'start_at', 'end_at', 'seconds')
        actual = [[item[key] for key in keys] for item in (first, second)]
        self.assertEqual(actual, expected)
        self.assertIsNone(first['consult'])
        self.assertEqual(second['consult'], 'C1')
        self.assertEqual([first['start_seq'], first['end_seq'], second['start_seq'], second['end_seq']],
                         [call['answer_seq'], transfer['seq'], transfer['seq'], ended['seq']])
        totals = {'calls': 1, 'intervals': 2, 'seconds': 7}
        self.assertEqual(report['totals'], totals)
        stored = self.api('report', report=report['report'])
        self.assertEqual(stored, report)
        scenario('v7', {'answer_at': 2, 'handoff_at': 5, 'hangup_at': 9}, expected, actual,
                 totals, stored['totals'], ['app/switch/events.py', 'app/review/timeline.py',
                                           'app/review/durations.py', 'app/review/closeout.py'],
                 'Independent subtraction gives 5−2 and 9−5; both intervals belong to one answered call.')

    def test_same_second_boundaries(self):
        call, _, _, transfer, ended = self.transfer_then_end(same_second=True)
        report = self.seal()
        first, second = report['intervals']
        self.assertEqual(report['totals'], {'calls': 1, 'intervals': 2, 'seconds': 0})
        self.assertEqual([(first['start_seq'], first['end_seq']), (second['start_seq'], second['end_seq'])],
                         [(call['answer_seq'], transfer['seq']), (transfer['seq'], ended['seq'])])
        self.assertLess(call['answer_seq'], transfer['seq'])
        self.assertLess(transfer['seq'], ended['seq'])

    def test_hangup_releases_host(self):
        _, _, target, _, ended = self.transfer_then_end()
        self.assertEqual(ended['effect'], 'call_ended')
        self.assertEqual(self.line('A')['state'], 'ended')
        self.assertIsNone(self.exchange('occupied', phone='Phone S2'))
        event, = self.events('end')
        self.assertEqual((event['source'], event['seq']), (target, ended['seq']))
        self.assertEqual(self.caller_exit('A'), ended)
        self.fails('id_conflict', 'exit', call='A', action='end-A', role='host', tenure=target)

    def test_current_host_exit(self):
        self.open_shift()
        original = self.seat('S1')
        self.incoming('A')
        target = self.seat('S2')
        self.start_consult(target)
        self.fails('wrong_participant', 'exit', call='A', action='wrong', role='host', tenure=target)
        outcome = self.api('exit', call='A', action='current', role='host', tenure=original)
        self.assertEqual(outcome['effect'], 'call_ended')
        self.assertEqual(outcome['closed_consult'], 'C1')
        self.assertEqual(self.api('consult_state', consult='C1')['actual']['listeners'], [])
        self.assertEqual(self.seal()['totals']['calls'], 1)

    def test_active_call_blocks_close(self):
        self.open_shift()
        self.seat('S1')
        self.incoming('A')
        self.fails('unfinished_calls', 'close_shift', shift='night', request='close')
        self.assertEqual(self.fails('unknown_report', 'report', report='report:night'), 404)
        self.assertEqual(self.open_shift()['state'], 'open')
        self.caller_exit('A')
        report = self.seal()
        self.assertEqual(report['totals']['calls'], 1)
        self.assertEqual(self.seal(), report)

    def test_waiting_blocks_close(self):
        self.open_shift()
        self.incoming('A')
        self.assertEqual(self.events('answer'), [])
        self.fails('unfinished_calls', 'close_shift', shift='night', request='close')
        self.fails('unknown_report', 'report', report='report:night')
        self.assertEqual(self.queue(), ['A'])
        self.assertEqual(self.open_shift()['state'], 'open')
        self.seat('S1')
        self.caller_exit('A')
        self.assertEqual(self.seal()['totals']['calls'], 1)

    def test_waiting_exit_empty(self):
        self.open_shift()
        self.incoming('A')
        self.fails('wrong_participant', 'exit', call='A', action='wrong', role='caller', caller='somebody')
        self.assertEqual(self.queue(), ['A'])
        end = self.caller_exit('A')
        self.assertEqual(end['effect'], 'waiting_ended')
        self.assertEqual(self.caller_exit('A'), end)
        self.assertEqual(self.queue(), [])
        self.assertEqual(self.seal()['totals'], {'calls': 0, 'intervals': 0, 'seconds': 0})

    def test_empty_report(self):
        self.open_shift()
        expected = {'calls': 0, 'intervals': 0, 'seconds': 0}
        report = self.seal()
        self.assertEqual(report['totals'], expected)
        self.assertEqual(report['intervals'], [])
        self.assertEqual(self.api('report', report=report['report']), report)

    def test_closed_rejects_incoming(self):
        self.open_shift()
        self.seal()
        self.fails('shift_closed', 'incoming', shift='night', call='A', caller='caller-A', at=0)
        self.assertEqual(self.open_shift()['state'], 'closed')
        self.assertEqual(self.queue(), [])

    def test_occupied_relief(self):
        self.open_shift()
        old = self.seat('S1')
        self.incoming('A')
        change = dict(shift='night', seat='S1', action='handover', tenure=old, host='Replacement')
        self.fails('seat_busy', 'duty', **change)
        self.assertEqual(self.api('duty_state', tenure=old)['state'], 'on')
        self.assertEqual(self.api('relief', shift='night'), [])
        self.caller_exit('A')
        new = self.api('duty', **change)
        self.assertNotEqual(new['tenure'], old)
        self.assertEqual(new['phone'], 'Phone S1')

    def test_fixed_report_replay(self):
        self.transfer_then_end()
        report = self.seal()
        alias = self.seal(request='another-close')
        self.assertEqual(alias, report)
        self.restart_desk()
        self.assertEqual(self.seal(), report)
        self.assertEqual(self.seal(request='another-close'), report)
        self.assertEqual(self.api('report', report=report['report']), report)
        self.open_shift('next')
        self.fails('id_conflict', 'close_shift', shift='next', request='another-close')


class TestTimeline(unittest.TestCase):
    def test_bad_formal_histories_are_rejected(self):
        start = SwitchEvent(1, 'night', 'A', 'answer', 2, None, 1, None)
        duplicate = SwitchEvent(1, 'night', 'A', 'end', 3, 1, None, None)
        reverse = SwitchEvent(2, 'night', 'A', 'end', 1, 1, None, None)
        wrong = SwitchEvent(2, 'night', 'A', 'end', 4, 2, None, None)
        for events, code in [([start], 'incomplete_timeline'), ([start, duplicate], 'inconsistent_timeline'),
                             ([start, reverse], 'inconsistent_timeline'), ([start, wrong], 'inconsistent_timeline')]:
            with self.subTest(events=events):
                with self.assertRaises(Fault) as error:
                    build_host_intervals(events)
                self.assertEqual(error.exception.code, code)
