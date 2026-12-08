from dataclasses import dataclass

from app.core import Fault


@dataclass(frozen=True)
class DurationSummary:
    calls: int
    intervals: int
    seconds: int


def interval_seconds(interval):
    duration = interval.end_at - interval.start_at
    if duration < 0:
        raise Fault('inconsistent_timeline')
    return duration


def summarize_durations(intervals):
    calls = {interval.call for interval in intervals}
    return DurationSummary(len(calls), len(intervals), sum(interval_seconds(interval) for interval in intervals))
