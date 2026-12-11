from django.db.models import Count, Q
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from adminauth.access_policy import department_courses, has_department_menu
from helpers.college_scope import current_scope

from adminauth.models import UserAdmin
from adminauth.portal import PortalView, is_portal_admin, person_name
from course.models import Course, LessonPlan, LessonPlanExecution, LessonPlanUnit, Subject
from helpers.validations import CustomPagination
from master.models import AcademicYear, ClassGroup, Semester


class StaffLectureReport(PortalView):
    def get(self, request):
        user = request.user
        if not isinstance(user, UserAdmin) or not (is_portal_admin(user) or has_department_menu(user, "/lms/staff-lecture-report")):
            raise PermissionDenied()
        org = user.og_code
        faculty = UserAdmin.objects.filter(og_code=org, role=5, isActive=True).order_by("first_name", "last_name", "id")
        if not is_portal_admin(user):
            faculty = faculty.filter(department_id=user.department_id) if user.department_id else faculty.none()
        faculty_options = [{"id": str(member.id), "name": person_name(member)} for member in faculty]
        names = {member["id"]: member["name"] for member in faculty_options}
        plans = LessonPlan.objects.filter(og_code=org, isActive=True, prepared_by__in=names)
        if current_scope() and not is_portal_admin(user):
            plans = plans.filter(course_id__in=department_courses(user))
        if member := request.query_params.get("faculty_id"):
            validated = str(serializers.UUIDField().run_validation(member))
            plans = plans.filter(prepared_by=validated)

        scope_models = {
            "academic_year_id": (AcademicYear, "academic_year_name"),
            "course_id": (Course, "course_name"),
            "class_id": (ClassGroup, "class_name"),
            "semester_id": (Semester, "semester_name"),
            "subject_id": (Subject, "subject_name"),
        }
        integer = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
        options = {}
        for field, (model, label) in scope_models.items():
            catalog = model.objects.filter(pk__in=plans.order_by().values(field)).order_by(label, "id")
            if model is Subject:
                options[field] = [{"id": pk, "label": f"{code} · {name}"} for pk, name, code in catalog.values_list("id", label, "subject_code")]
            elif model is ClassGroup:
                options[field] = [{"id": pk, "label": f"{name} {division or ''}".strip()} for pk, name, division in catalog.values_list("id", label, "division")]
            else:
                options[field] = [{"id": pk, "label": name} for pk, name in catalog.values_list("id", label)]
        for field in scope_models:
            if value := request.query_params.get(field):
                plans = plans.filter(**{field: integer.run_validation(value)})
        labels = {field: {row["id"]: row["label"] for row in rows} for field, rows in options.items()}
        paginator = CustomPagination()
        page = list(paginator.paginate_queryset(plans.order_by("prepared_by", "course_id", "semester_id", "subject_id", "id"), request, self))
        plan_ids = [plan.id for plan in page]
        grouped_units = LessonPlanUnit.objects.filter(
            og_code=org, isActive=True, lesson_plan_id__in=plan_ids,
        ).order_by().values("lesson_plan_id").annotate(
            units=Count("id"), complete=Count("id", filter=Q(status="COMPLETE")),
            incomplete=Count("id", filter=Q(status="INCOMPLETE")), pending=Count("id", filter=Q(status="PENDING")),
        )
        unit_counts = {row["lesson_plan_id"]: row for row in grouped_units}
        executions = LessonPlanExecution.objects.filter(
            isActive=True, og_code=org, lesson_plan_id__in=plan_ids, lecture_entry_id__isnull=False,
        ).order_by().values("lesson_plan_id").annotate(conducted=Count("lecture_entry_id", distinct=True))
        lecture_counts = {row["lesson_plan_id"]: row["conducted"] for row in executions}
        result = []
        for plan in page:
            counts = unit_counts.get(plan.id, {"units": 0, "complete": 0, "incomplete": 0, "pending": 0})
            result.append({
                "id": plan.id, "title": plan.title, "faculty_name": names.get(plan.prepared_by, ""), "status": plan.status,
                "planned_lectures": plan.total_planned_lectures, "conducted_lectures": lecture_counts.get(plan.id, 0),
                **{field.removesuffix("_id"): labels[field].get(getattr(plan, field), "") for field in scope_models},
                **counts,
            })
        current_year = AcademicYear.objects.filter(
            og_code=org, isActive=True, status=True, is_current=True,
        ).values("id", "academic_year_name").first()
        return Response({**paginator.get_paginated_response(result), "faculty": faculty_options,
                         "options": options, "current_year": current_year})
