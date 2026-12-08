from pathlib import Path

from app.__main__ import read_sample, run_sample
from tests.support import HotlineCase, scenario


class TestDay(HotlineCase):
    def test_evening_script(self):
        report = run_sample(self.url, read_sample(Path('samples/day.json')))
        history = self.events(shift='evening')
        answers = [event['call'] for event in history if event['kind'] == 'answer']
        self.assertEqual(answers, ['甲', '乙', '丙'])
        segments = {call: [(item['start_at'], item['end_at'], item['seconds'])
                           for item in report['intervals'] if item['call'] == call] for call in answers}
        expected = {'甲': [(2, 5, 3), (5, 9, 4)], '乙': [(5, 7, 2)], '丙': [(7, 7, 0)]}
        self.assertEqual(segments, expected)
        totals = {'calls': 3, 'intervals': 4, 'seconds': 9}
        self.assertEqual(report['totals'], totals)
        self.assertEqual(self.queue('evening'), [])
        self.assertEqual(self.api('report', report=report['report']), report)
        scenario('v7.same_second_boundaries', {'sample': 'samples/day.json', 'call': '丙'},
                 {'丙': [(7, 7, 0)]}, {'丙': segments['丙']}, totals, report['totals'],
                 ['app/intake/dispatch.py', 'app/review/timeline.py', 'app/review/durations.py'],
                 'Both C endpoints are at second seven. The four intervals sum to 3 + 4 + 2 + 0.')

    def test_wait_only_script_and_repeat(self):
        script = read_sample(Path('samples/empty.json'))
        first = run_sample(self.url, script)
        self.assertEqual(first['totals'], {'calls': 0, 'intervals': 0, 'seconds': 0})
        self.assertEqual([event['kind'] for event in self.events(shift='silent')], ['waiting_exit'])
        self.restart_desk()
        self.assertEqual(run_sample(self.url, script), first)
