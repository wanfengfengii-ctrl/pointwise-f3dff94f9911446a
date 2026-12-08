import unittest
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from app.__main__ import running
from app.switch.service import serve_switch
from tests.support import HotlineCase, Relay


class InterruptFixture(HotlineCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="interrupt-seed-")
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.desk_path = root / "hotline.sqlite3"
        self.switch_path = root / "switch.sqlite3"
        self.desk_context = None
        self.services = ExitStack()
        self.addCleanup(self.stop_services)
        self.start_services()

    def start_services(self):
        self.switch_url = self.services.enter_context(running(serve_switch(self.switch_path)))
        self.relay = Relay(self.switch_url)
        self.relay_url = self.services.enter_context(running(self.relay.server))
        self.start_desk()

    def stop_services(self):
        try:
            self.stop_desk()
        finally:
            self.services.close()

    def reopen(self):
        self.stop_services()
        self.start_services()

    def waiting_pair(self):
        self.open_shift()
        tenure = self.seat("P")
        self.clock(2)
        first = self.incoming("A", 2)
        self.clock(5)
        waiting = self.incoming("B", 5)
        self.assertEqual(waiting["state"], "waiting")
        self.assertEqual(self.queue(), ["B"])
        return tenure, first["answer_seq"]


class TestOrdinaryCalls(InterruptFixture):
    def test_original_line_stays_on_a_busy_phone(self):
        tenure, first = self.waiting_pair()
        reply = self.exchange("answer_call", attempt="seed:busy", shift="night", call="B",
                              caller="caller-B", tenure=tenure, phone="Phone P")
        self.assertEqual(reply, {"call": "B", "status": "busy", "seq": None})
        self.clock(7)
        self.caller_exit("B")
        self.assertEqual(self.line("A")["answer_seq"], first)
        self.clock(9)
        self.caller_exit("A")
        report = self.seal()
        self.assertEqual(report["totals"], {"calls": 1, "intervals": 1, "seconds": 7})
        interval, = report["intervals"]
        self.assertEqual((interval["call"], interval["start_at"], interval["end_at"]), ("A", 2, 9))

    def test_other_seat_keeps_its_actual_answer_after_reopen(self):
        _, first = self.waiting_pair()
        gate = self.relay.install("answer_call", "after", drop=True)
        try:
            other = self.seat("Q")
            self.assertTrue(gate.arrived.is_set())
            self.assertEqual(self.queue(), ["B"])
            actual = self.exchange("connection", call="B")
            self.assertEqual(actual["tenure"], other)
            self.assertEqual(actual["answer_seq"], gate.value["seq"])
        finally:
            self.relay.remove("answer_call", "after")
        self.reopen()
        self.assertEqual(self.incoming("B", 5)["answer_seq"], actual["answer_seq"])
        self.assertEqual(self.queue(), [])
        self.assertEqual(self.line("A")["answer_seq"], first)
        self.assertEqual(self.line("B"), actual)
        self.assertEqual([event["seq"] for event in self.events("answer")], [first, actual["answer_seq"]])


if __name__ == "__main__":
    unittest.main(verbosity=2)
