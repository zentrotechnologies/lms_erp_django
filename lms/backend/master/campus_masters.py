from rest_framework.exceptions import PermissionDenied

from helpers.college_scope import current_college
from .models import AcademicYear, CampusMasterAssignment, Semester

DIRECT_MASTERS = {"academic-year": AcademicYear, "semester": Semester}


def available_master_ids(org, college, kind):
    if not college:
        return None
    mappings = CampusMasterAssignment.objects.filter(
        og_code=org, college_id=str(college), kind=kind, isActive=True,
    ).order_by()
    if mappings.exists():
        return mappings.filter(isActive=True).values("shared_id")
    if CampusMasterAssignment.objects.filter(og_code=org, college_id=str(college), kind=kind).exists():
        return mappings.none().values("shared_id")
    return None


def available_master_queryset(queryset, org, kind):
    allowed = available_master_ids(org, current_college(), kind)
    return queryset if allowed is None else queryset.filter(pk__in=allowed)


def check_new_record_masters(record, scope):
    if not scope or not scope.college or not record._state.adding:
        return
    supported = {
        "candidate.admissionapplication", "candidate.candidate", "enrollments.enrollments",
        "course.facultycourseallocation", "course.studentsubjectallocation", "course.lessonplan", "course.studymaterial",
        "schedule.timetabletemplate", "schedule.practicalbatch", "schedule.lectureentry",
    }
    if record._meta.label_lower not in supported:
        return
    for kind, field in (("academic-year", "academic_year_id"), ("semester", "semester_id")):
        if value := getattr(record, field, None):
            allowed = available_master_ids(scope.org, scope.college, kind)
            if allowed is not None and not allowed.filter(shared_id=value).exists():
                raise PermissionDenied(f"Select a {kind.replace('-', ' ')} assigned to this college.")
