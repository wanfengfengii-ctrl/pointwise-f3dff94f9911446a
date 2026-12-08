from app.roster.seats import get_tenure, list_shift_seats


def list_answer_candidates(db, shift, switch, skipped=()):
    for seat in list_shift_seats(db, shift):
        if seat.state == 'on' and seat.tenure not in skipped:
            if switch('occupied', phone=seat.phone) is None:
                yield seat


def can_receive_consultation(db, shift, tenure, switch):
    seat = get_tenure(db, tenure)
    return (seat.shift == shift and seat.state == 'on'
            and switch('occupied', phone=seat.phone) is None)
