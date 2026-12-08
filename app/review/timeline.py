from dataclasses import dataclass

from app.core import Fault


@dataclass(frozen=True)
class HostInterval:
    call: str
    host_tenure: int
    consult: str | None
    start_seq: int
    end_seq: int
    start_at: int
    end_at: int


def _interval(start, end):
    if start.target != end.source:
        raise Fault('inconsistent_timeline')
    return HostInterval(start.call, start.target, start.consult, start.seq, end.seq, start.at, end.at)


def build_host_intervals(events):
    active = {}
    paused = set()
    answered = set()
    used_consults = set()
    intervals = []
    previous_seq = 0
    previous_at = 0
    for event in sorted(events, key=lambda item: item.seq):
        if event.seq <= previous_seq or event.at < previous_at:
            raise Fault('inconsistent_timeline')
        previous_seq, previous_at = event.seq, event.at
        if event.kind == 'answer':
            if event.call in answered or event.target is None or event.source is not None or event.consult is not None:
                raise Fault('inconsistent_timeline')
            answered.add(event.call)
            active[event.call] = event
        elif event.kind == 'pause':
            start = active.pop(event.call, None)
            if (start is None or start.shift != event.shift or event.source is None
                    or event.target is not None or event.consult is not None):
                raise Fault('inconsistent_timeline')
            intervals.append(_interval(start, event))
            paused.add(event.call)
        elif event.kind == 'resume':
            if (event.call in active or event.call not in paused or event.target is None
                    or event.source is not None or event.consult is not None):
                raise Fault('inconsistent_timeline')
            paused.discard(event.call)
            active[event.call] = event
        elif event.kind in ('handoff', 'end'):
            start = active.pop(event.call, None)
            if start is None:
                if event.kind == 'end' and event.call in paused:
                    paused.discard(event.call)
                    continue
                raise Fault('inconsistent_timeline')
            if start.shift != event.shift:
                raise Fault('inconsistent_timeline')
            intervals.append(_interval(start, event))
            if event.kind == 'handoff':
                if event.target is None or event.target == event.source or event.consult is None or event.consult in used_consults:
                    raise Fault('inconsistent_timeline')
                used_consults.add(event.consult)
                active[event.call] = event
            elif event.target is not None or event.consult != start.consult:
                raise Fault('inconsistent_timeline')
        elif event.kind not in ('waiting_exit', 'consult_exit', 'participation_exit'):
            raise Fault('inconsistent_timeline')
    if active or paused:
        raise Fault('incomplete_timeline')
    return intervals
