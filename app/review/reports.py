import json
from dataclasses import asdict, dataclass

from app.core import Fault, dump, lookup
from app.review.durations import interval_seconds, summarize_durations

SCHEMA = '''
CREATE TABLE IF NOT EXISTS shift_reports (
    report TEXT PRIMARY KEY, shift TEXT UNIQUE NOT NULL REFERENCES shifts(shift), body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS report_requests (
    request TEXT PRIMARY KEY, shift TEXT NOT NULL REFERENCES shift_reports(shift)
);
'''


@dataclass(frozen=True)
class ShiftReport:
    report: str
    shift: str
    request: str
    totals: dict
    intervals: list


def _read_report(row):
    return ShiftReport(**json.loads(row['body'])) if row is not None else None


def find_shift_report(db, shift):
    return _read_report(lookup(db, 'SELECT body FROM shift_reports WHERE shift = ?', shift))


def get_report(db, report):
    found = _read_report(lookup(db, 'SELECT body FROM shift_reports WHERE report = ?', report))
    if found is None:
        raise Fault('unknown_report', 404)
    return found


def verify_report_request(db, shift, request):
    old = lookup(db, 'SELECT shift FROM report_requests WHERE request = ?', request)
    if old is not None and old['shift'] != shift:
        raise Fault('id_conflict')


def bind_report_request(db, shift, request):
    verify_report_request(db, shift, request)
    db.execute('INSERT INTO report_requests VALUES (?, ?) ON CONFLICT(request) DO NOTHING', (request, shift))


def seal_report(db, shift, request, intervals):
    verify_report_request(db, shift, request)
    report = find_shift_report(db, shift)
    if report is None:
        totals = asdict(summarize_durations(intervals))
        segments = [{**asdict(interval), 'seconds': interval_seconds(interval)} for interval in intervals]
        report = ShiftReport(f'report:{shift}', shift, request, totals, segments)
        db.execute('INSERT INTO shift_reports VALUES (?, ?, ?)', (report.report, shift, dump(asdict(report))))
    bind_report_request(db, shift, request)
    return report
