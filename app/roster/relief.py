from dataclasses import dataclass

from app.core import Fault, read_record
from app.roster.seats import enroll_seat, get_tenure

SCHEMA = '''
CREATE TABLE IF NOT EXISTS relief (
    tenure INTEGER PRIMARY KEY REFERENCES tenures(tenure),
    shift TEXT NOT NULL, next_tenure INTEGER REFERENCES tenures(tenure)
);
'''


@dataclass(frozen=True)
class ReliefRecord:
    tenure: int
    shift: str
    next_tenure: int | None


def handover_seat(db, seat, switch, replacement=None):
    if switch('occupied', phone=seat.phone) is not None:
        raise Fault('seat_busy')
    db.execute("UPDATE tenures SET state = 'off' WHERE tenure = ?", (seat.tenure,))
    current = get_tenure(db, seat.tenure)
    successor = None
    if replacement is not None:
        current = enroll_seat(db, seat.shift, seat.seat, replacement, seat.phone)
        successor = current.tenure
    db.execute('INSERT INTO relief VALUES (?, ?, ?)', (seat.tenure, seat.shift, successor))
    return current


def list_relief_records(db, shift):
    return [read_record(ReliefRecord, row) for row in db.execute(
        'SELECT * FROM relief WHERE shift = ? ORDER BY tenure', (shift,))]
