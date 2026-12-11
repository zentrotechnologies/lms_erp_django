from datetime import date

UNPAID_LEAVE = "Unpaid (salary deduction)"


def leave_segments(request):
    if not request.leave_allocations:
        yield request.leave_type, request.start_date, request.end_date
        return
    for part in request.leave_allocations:
        yield part["leave_type"], date.fromisoformat(part["start_date"]), date.fromisoformat(part["end_date"])


def leave_type_on(request, day):
    return next((kind for kind, start, end in leave_segments(request) if start <= day <= end), request.leave_type)
