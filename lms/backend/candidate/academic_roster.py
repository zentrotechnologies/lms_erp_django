from uuid import UUID

from enrollments.models import Enrollments

from .models import AdmissionApplication


def academic_roster_classes(org, academic_year_id, course_id, student_ids=None):
    applications = AdmissionApplication.objects.filter(
        og_code=org, academic_year_id=str(academic_year_id), course_id=str(course_id), isActive=True,
    )
    placements = Enrollments.objects.filter(
        og_code=org, academic_year_id=academic_year_id, course=str(course_id),
        source__in=("ADMISSION", "PROMOTION"), enrollments_status="2", isActive=True,
    )
    if student_ids is not None:
        ids = [str(student_id) for student_id in student_ids]
        applications = applications.filter(candidate_id__in=ids)
        placements = placements.filter(candidate__in=ids)

    classes = {}
    for student_id, class_id in placements.order_by("-id").values_list("candidate", "class_group_id").iterator():
        try:
            classes.setdefault(str(UUID(student_id)), str(class_id) if class_id is not None else None)
        except (TypeError, ValueError, AttributeError):
            continue
    for student_id, class_id in applications.order_by("-createdAt", "-id").values_list("candidate_id", "class_group_id").iterator():
        try:
            classes.setdefault(str(UUID(student_id)), class_id)
        except (TypeError, ValueError, AttributeError):
            continue
    return classes
