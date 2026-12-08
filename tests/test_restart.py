from app.__main__ import running
from app.core import database, lookup, post
from app.intake.service import initialize_hotline
from app.switch.service import initialize_switch, serve_switch
from tests.support import HotlineCase


class TestRestart(HotlineCase):
    def test_restart_preserves_shift(self):
        self.open_shift()
        seat = self.seat('S1')
        self.clock(2)
        first = self.incoming('A', 2)
        self.seat('S1', 'away', tenure=seat)
        self.incoming('B', 2)
        original_line = self.line('A')
        original_events = self.events()
        self.stop_desk()
        for _ in range(2):
            initialize_hotline(self.desk_path)
            initialize_switch(self.switch_path)
        with running(serve_switch(self.switch_path)) as reopened_switch:
            self.relay.switch_url = reopened_switch
            self.start_desk()
            try:
                self.assertEqual(self.open_shift(), {'opened_at': 0, 'shift': 'night', 'state': 'open'})
                self.assertEqual(self.api('duty_state', tenure=seat)['state'], 'away')
                self.assertEqual(self.line('A'), original_line)
                self.assertEqual(self.events(), original_events)
                self.assertEqual(self.incoming('A', 2), first)
                self.assertEqual(self.queue(), ['B'])
                self.assertEqual(post(reopened_switch, 'clock'), {'at': 2})
                self.caller_exit('A')
                self.assertEqual(self.queue(), ['B'])
                self.seat('S1', 'back', tenure=seat)
                self.assertGreater(self.line('B')['answer_seq'], first['answer_seq'])
            finally:
                self.stop_desk()

    def test_only_one_persisted_report(self):
        self.open_shift()
        first = self.seal()
        self.restart_desk()
        self.assertEqual(self.seal(), first)
        self.assertEqual(self.seal(request='second'), first)
        self.assertEqual(self.api('report', report=first['report']), first)
        with database(self.desk_path) as db:
            row = lookup(db, 'SELECT COUNT(*) AS reports FROM shift_reports WHERE shift = ?', 'night')
        self.assertEqual(row['reports'], 1)
