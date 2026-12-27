"""Leave entitlements and the approved payment decision for each calendar date."""
from datetime import date, timedelta
from decimal import Decimal

from .leave_payments import UNPAID_LEAVE, leave_segments
from .models import LeaveApplication, LeaveType


def policy(name):
    key = name.strip().lower()
    return {"casual": "casual", "casual leave": "casual", "cl": "casual",
            "medical": "medical", "medical leave": "medical", "ml": "medical",
            "paid leave": "deduct", UNPAID_LEAVE.lower(): "deduct"}.get(key)


def july(day):
    return date(day.year - (day.month < 7), 7, 1)


def earned(day):
    return 2 * ((day.month - 7) % 12 + 1)


def history(employee, start, end, exclude=None):
    return LeaveApplication.objects.filter(
        applicant_id=str(employee.pk), og_code=employee.og_code, isActive=True,
        start_date__lte=end, end_date__gte=start, status__in=("PENDING", "APPROVED"),
    ).exclude(pk=exclude)


def policy_error(employee, name, start, end, days, exclude):
    if policy(name) != "medical":
        return
    if days < 3:
        return "Medical leave requires at least three full days."
    until = date(july(end).year + 1, 6, 30)
    for leave in history(employee, july(start), until, exclude):
        if any(policy(kind) == "medical" and first <= until and last >= july(start)
               for kind, first, last in leave_segments(leave)):
            return "Only one medical leave request is allowed per July–June academic year."


def casual_usage(requests):
    used = {}
    for leave in requests:
        if leave.status != "APPROVED":
            continue
        for kind, first, last in leave_segments(leave):
            if policy(kind) != "casual":
                continue
            day = first
            while day <= last:
                units = Decimal("0.5" if leave.day_type == "Half Day" else "1")
                used[day] = used.get(day, 0) + payment_on(leave, day, units)
                day += timedelta(days=1)
    return used


def payment_on(leave, day, default=None):
    for part in leave.leave_allocations or []:
        if "payments" in part and day.isoformat() in part["payments"]:
            return Decimal(part["payments"][day.isoformat()])
    return default


def casual_room(used, day):
    # Reserve already approved future dates even when requests arrive out of order.
    first = july(day)
    return max(Decimal(0), min(
        Decimal(2 * month) - sum(value for d, value in used.items()
                                 if july(d) == first and earned(d) <= 2 * month)
        for month in range(earned(day) // 2, 13)
    ))


def payment_plan(employee, leave, remaining=None):
    parts = []
    used = {}
    if any(policy(k) == "casual" for k, _, _ in leave_segments(leave)):
        used = casual_usage(history(employee, july(leave.start_date),
                                    date(july(leave.end_date).year + 1, 6, 30), leave.pk))
    for kind, first, last in leave_segments(leave):
        deductible = policy(kind) == "deduct" or (not policy(kind) and LeaveType.objects.filter(
            og_code=leave.og_code, leave_type_name__iexact=kind, is_paid=False, isActive=True,
        ).exists())
        units = Decimal("0.5" if leave.day_type == "Half Day" else "1")
        days = (last - first).days + 1
        payments = {}
        for index in range(days):
            day = first + timedelta(days=index)
            amount = Decimal(0) if deductible else units
            if policy(kind) == "casual":
                amount = min(amount, casual_room(used, day))
            if remaining is not None:
                amount = min(amount, remaining)
                remaining -= amount
            if policy(kind) == "casual":
                used[day] = amount
            payments[day.isoformat()] = str(amount)
        parts.append(dict(leave_type=kind, start_date=first.isoformat(), end_date=last.isoformat(),
                          days=str(days * units), payments=payments,
                          paid_days=str(sum(map(Decimal, payments.values())))))
    return parts
