from datetime import timedelta
from decimal import Decimal

from adminauth.models import UserAdmin
from django.db.models import Q
from master.models import AcademicYear

from .leave_payments import UNPAID_LEAVE, leave_segments
from .policy import policy, policy_error, casual_usage, earned, july, history
from .models import LeaveApplication, LeaveDesignationChange, LeaveType, LeaveTypeAllotment
from .staff_workspace import staff_today


def leave_days(start, end, day_type):
    return Decimal("0.5") if day_type == "Half Day" else Decimal((end - start).days + 1)


def leave_years(org):
    return AcademicYear.objects.filter(
        og_code=org, isActive=True, start_date__isnull=False, end_date__isnull=False,
    ).order_by("start_date", "id")


def leave_balances(employee, year, exclude_leave=None):
    years = list(leave_years(employee.og_code).filter(start_date__lte=year.start_date))
    changes = list(LeaveDesignationChange.objects.filter(
        employee_id=employee.id, og_code=employee.og_code, isActive=True,
    ).order_by("effective_date", "id"))
    types = {kind.id: kind for kind in LeaveType.objects.filter(og_code=employee.og_code, isActive=True)}
    grants = LeaveTypeAllotment._base_manager.filter(
        Q(college_id__isnull=True) | Q(college_id=employee.college_id),
        og_code=employee.og_code, academic_year_id__in=[entry.id for entry in years],
        leave_type_id__in=types, isActive=True,
    ).order_by("id")
    by_scope = {}
    for grant in grants:
        policies = by_scope.setdefault((grant.academic_year_id, grant.designation_id), {})
        key = grant.leave_type_id
        if key not in policies or grant.college_id:
            policies[key] = grant
    requests = list(LeaveApplication.objects.filter(
        applicant_id=str(employee.id), og_code=employee.og_code, isActive=True,
        start_date__lte=year.end_date, end_date__isnull=False,
        status__in=("APPROVED", "PENDING"),
    ).exclude(pk=exclude_leave))

    previous = {}
    results = []
    for entry in years:
        results = []
        if employee.joining_date and employee.joining_date > entry.end_date:
            previous = {}
            continue
        if entry.end_date >= staff_today():
            designation = employee.designation
        else:
            next_change = next((item for item in changes if item.effective_date > entry.end_date), None)
            designation = next_change.previous_designation_id if next_change else employee.designation
        for grant in by_scope.get((entry.id, designation), {}).values():
            kind = types[grant.leave_type_id]
            carry = min(grant.carry_forward_cap, max(Decimal(0), previous.get(kind.id, Decimal(0))))
            planned = approved = Decimal(0)
            for request in requests:
                for leave_type, part_start, part_end in leave_segments(request):
                    if leave_type.casefold() != kind.leave_type_name.casefold():
                        continue
                    start, end = max(entry.start_date, part_start), min(entry.end_date, part_end)
                    if start > end:
                        continue
                    quantity = leave_days(start, end, request.day_type)
                    planned += quantity
                    if request.status == "APPROVED":
                        approved += quantity
            total = grant.allowed + grant.opening_balance + carry
            results.append({
                "id": grant.id, "leave_type_id": kind.id, "leave_type": kind.leave_type_name,
                "units": kind.units, "is_paid": kind.is_paid, "allowed": grant.allowed,
                "planned": planned, "opening_balance": grant.opening_balance,
                "carried_forward": carry, "carry_forward_cap": grant.carry_forward_cap,
                "available": total - planned, "remaining_after_approved": total - approved,
                "academic_year_id": entry.id, "designation_id": designation,
            })
        previous = {row["leave_type_id"]: row["remaining_after_approved"] for row in results}
    results = [row for row in results if not policy(row["leave_type"])]
    today = staff_today()
    as_of = min(max(today, year.start_date), year.end_date)
    used = casual_usage(history(employee, july(as_of), as_of, exclude_leave))
    spent = sum(value for day, value in used.items() if july(as_of) <= day <= as_of)
    for key, label in (("casual", "Casual Leave"), ("medical", "Medical Leave"), ("deduct", "Paid Leave")):
        kind = next((item for item in types.values() if policy(item.leave_type_name) == key), None)
        allowed = earned(as_of) if key == "casual" else (1 if key == "medical" else 0)
        carried = 0
        planned = 0
        if key == "casual":
            prior = sum(value for day, value in used.items() if july(as_of) <= day < as_of.replace(day=1))
            carried = max(0, allowed - 2 - prior)
            allowed = 2
            planned = spent - prior
        if key == "medical":
            planned = int(bool(policy_error(employee, label, as_of, as_of, 3, exclude_leave)))
        results.append(dict(leave_type_id=kind.id if kind else None, leave_type=kind.leave_type_name if kind else label,
                            units="requests" if key == "medical" else "days", is_paid=key != "deduct",
                            allowed=allowed, planned=planned, opening_balance=0, carried_forward=carried,
                            available=max(0, allowed + carried - planned), academic_year_id=year.pk))
    return results


def validate_leave_balance(employee, leave_type, start, end, day_type, exclude_leave=None):
    overlap = LeaveApplication.objects.filter(
        applicant_id=str(employee.id), og_code=employee.og_code, isActive=True,
        start_date__lte=end, end_date__gte=start, status__in=("APPROVED", "PENDING"),
    ).exclude(pk=exclude_leave)
    if overlap.exists():
        return "You already have an approved or pending application for these dates."
    if isinstance(leave_type, str) and policy(leave_type):
        return policy_error(employee, leave_type, start, end, leave_days(start, end, day_type), exclude_leave)
    cursor = start
    for year in leave_years(employee.og_code).filter(start_date__lte=end, end_date__gte=start):
        if year.start_date > cursor:
            break
        until = min(year.end_date, end)
        if until < cursor:
            continue
        if leave_type != UNPAID_LEAVE:
            balance = next((row for row in leave_balances(employee, year, exclude_leave)
                            if row["leave_type_id"] == leave_type.id), None)
            if balance is None or balance["available"] < leave_days(cursor, until, day_type):
                return f"Insufficient {leave_type.leave_type_name} balance for {year.academic_year_name}."
        cursor = until + timedelta(days=1)
        if cursor > end:
            return None
    return "The selected dates must fall within configured academic years."


def assigned_hod(employee):
    if str(employee.faculty_sub_role or "").upper() == "HOD" or not employee.department_id:
        return None
    candidates = UserAdmin.objects.filter(
        og_code=employee.og_code, department_id=employee.department_id,
        faculty_sub_role="HOD", isActive=True, deactivate=False,
    ).exclude(pk=employee.id).order_by("id")
    if employee.reporting_to:
        from uuid import UUID
        try:
            preferred = candidates.filter(pk=UUID(str(employee.reporting_to))).first()
        except ValueError:
            preferred = None
        if preferred:
            return preferred
    return candidates.first()
