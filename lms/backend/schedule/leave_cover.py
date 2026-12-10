from django.db.models import Q

from attendance.models import LeaveAdjacentLecture


def covers_for_day(org, day):
    return LeaveAdjacentLecture.objects.filter(og_code=org, lecture_date=day, status="RESCHEDULED", isActive=True)


def assigned_slot_filter(org, day, employee_id):
    covers = covers_for_day(org, day)
    return (
        Q(faculty_id=employee_id) & ~Q(pk__in=covers.exclude(slot_id__isnull=True).values("slot_id"))
    ) | Q(pk__in=covers.filter(adjacent_faculty_id=employee_id).values("slot_id"))


def lecture_faculty(slot, day):
    cover = covers_for_day(slot.og_code, day).filter(slot_id=slot.id).values_list("adjacent_faculty_id", flat=True).first()
    return cover or str(slot.faculty_id)
