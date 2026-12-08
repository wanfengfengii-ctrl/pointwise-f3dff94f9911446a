from dataclasses import dataclass

from app.core import Fault, lookup, read_record

SCHEMA = '''
CREATE TABLE IF NOT EXISTS tenures (
    tenure INTEGER PRIMARY KEY AUTOINCREMENT, shift TEXT NOT NULL REFERENCES shifts(shift),
    seat TEXT NOT NULL, host TEXT NOT NULL, phone TEXT NOT NULL, state TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS current_seat ON tenures(shift, seat) WHERE state != 'off';
CREATE UNIQUE INDEX IF NOT EXISTS current_phone ON tenures(phone) WHERE state != 'off';
'''


@dataclass(frozen=True)
class SeatTenure:
    tenure: int
    shift: str
    seat: str
    host: str
    phone: str
    state: str


def get_tenure(db, tenure):
    row = lookup(db, 'SELECT * FROM tenures WHERE tenure = ?', tenure)
    if row is None:
        raise Fault('unknown_tenure', 404)
    return read_record(SeatTenure, row)


def find_current_seat(db, shift, seat):
    return read_record(SeatTenure, lookup(db,
        "SELECT * FROM tenures WHERE shift = ? AND seat = ? AND state != 'off'", shift, seat))


def list_shift_seats(db, shift):
    rows = db.execute("SELECT * FROM tenures WHERE shift = ? AND state != 'off' ORDER BY seat", (shift,))
    return [read_record(SeatTenure, row) for row in rows]


def enroll_seat(db, shift, seat, host, phone):
    if find_current_seat(db, shift, seat) is not None or lookup(db,
            "SELECT tenure FROM tenures WHERE phone = ? AND state != 'off'", phone):
        raise Fault('seat_in_use')
    tenure = db.execute('INSERT INTO tenures (shift, seat, host, phone, state) VALUES (?, ?, ?, ?, ?)',
                        (shift, seat, host, phone, 'on')).lastrowid
    return get_tenure(db, tenure)
