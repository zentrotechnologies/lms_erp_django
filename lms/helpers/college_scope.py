"""College scope for the scoped LMS models. Set by verified API authentication."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from uuid import UUID

from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.db.models.functions import Cast
from rest_framework.exceptions import PermissionDenied

COLLEGE_HEADER = "X-College-ID"
_state = ContextVar("college_scope", default=None)


@dataclass(frozen=True)
class CollegeScope:
    org: str
    college: str | None
    role: int
    actor_id: str | None = None
    department: int | None = None


def current_scope():
    return _state.get()


def limit_department(department):
    _state.set(replace(current_scope(), department=department))


def current_college():
    scope = current_scope()
    return scope.college if scope else None


@contextmanager
def use_scope(scope):
    token = _state.set(scope)
    try:
        yield
    finally:
        _state.reset(token)


def college_scope_middleware(get_response):
    def middleware(request):
        with use_scope(None):
            return get_response(request)
    return middleware


def scope_authenticated_user(request, user):
    org = user.og_code
    if not org or not apps.get_model("master", "OrganizationCollegeSettings").objects.filter(pk=org, enabled=True).exists():
        if request.headers.get(COLLEGE_HEADER):
            raise PermissionDenied("College selection is unavailable for this organization.")
        return

    role = 6 if user._meta.model_name == "candidate" else user.role
    selection = request.headers.get(COLLEGE_HEADER)
    from adminauth.hr import is_org_hr
    if role == 2 or (role == 5 and is_org_hr(user)):
        college = selection
    else:
        college = str(user.college_id or "")
        if selection and selection != college:
            raise PermissionDenied("Select your own college.")
        if not college:
            raise PermissionDenied("Your account needs a college assignment.")
    if college:
        if not college.isascii() or not college.isdecimal() or len(college) > 18:
            raise PermissionDenied("Invalid college selection.")
        if not apps.get_model("master", "College").objects.filter(pk=int(college), og_code=org, isActive=True, status=True).exists():
            raise PermissionDenied("This college is unavailable.")
        college = str(int(college))
    _state.set(CollegeScope(org, college, role, str(user.pk)))


DEPARTMENT_COURSE_FIELDS = {
    "course.course": "pk",
    "course.courseclass": "course_id",
    "course.coursesubjects": "course_id",
    "course.facultycourseallocation": "course_id",
    "course.studentsubjectallocation": "course_id",
    "candidate.candidate": "course_id",
    "candidate.admissionapplication": "course_id",
    "enrollments.enrollments": "course",
    "schedule.timetabletemplate": "course_id",
    "schedule.practicalbatch": "course_id",
    "schedule.lectureentry": "course_id",
}


def department_course_ids(scope):
    mappings = apps.get_model("adminauth", "CollegeCourses")._base_manager.filter(
        og_code=scope.org, college_id=scope.college, isActive=True, department_id__isnull=False,
    ).order_by()
    local_courses = mappings.filter(department_id=scope.department).values("course_id")
    overridden = mappings.values("course_id")
    return apps.get_model("course", "Course")._base_manager.filter(
        Q(pk__in=local_courses) | Q(department_id=scope.department) & ~Q(pk__in=overridden),
        og_code=scope.org, isActive=True,
    ).order_by().values("pk")


def department_queryset(queryset, scope):
    model = queryset.model
    label = model._meta.label_lower
    if label == "adminauth.useradmin":
        return queryset.filter(department_id=scope.department, role=5)
    if label == "master.department":
        return queryset.filter(pk=scope.department)
    courses = department_course_ids(scope)
    if label == "schedule.timetableslot":
        templates = apps.get_model("schedule", "TimetableTemplate")._base_manager.filter(
            og_code=scope.org, college_id=scope.college, course_id__in=courses,
        ).order_by().values("pk")
        return queryset.filter(timetable_template_id__in=templates)
    if field := DEPARTMENT_COURSE_FIELDS.get(label):
        if field != "pk" and isinstance(model._meta.get_field(field), models.CharField):
            courses = courses.annotate(text_id=Cast("pk", models.CharField())).values("text_id")
        return queryset.filter(**{f"{field}__in": courses})
    return queryset


def check_department_write(model, values, scope):
    label = model._meta.label_lower
    if field := DEPARTMENT_COURSE_FIELDS.get(label):
        if field in values and not department_course_ids(scope).filter(pk=values[field]).exists():
            raise PermissionDenied("Select a course from your department.")
    if label == "schedule.timetableslot" and "timetable_template_id" in values:
        templates = apps.get_model("schedule", "TimetableTemplate").objects
        if not templates.filter(pk=values["timetable_template_id"], isActive=True).exists():
            raise PermissionDenied("Select a timetable from your department.")
    if label in ("schedule.timetableslot", "course.facultycourseallocation") and values.get("faculty_id"):
        try:
            faculty_id = UUID(str(values["faculty_id"]))
        except ValueError:
            raise PermissionDenied("Select a faculty member from your department.")
        if not apps.get_model("adminauth", "UserAdmin").objects.filter(pk=faculty_id, isActive=True, deactivate=False).exists():
            raise PermissionDenied("Select a faculty member from your department.")


def check_write(model, values, *, individual=False):
    scope = current_scope()
    if not scope:
        return
    if getattr(model, "org_shared", False):
        if scope.role != 2:
            raise PermissionDenied("Organization Admin access is required to change shared settings.")
        if values.get("og_code") not in (None, "", scope.org):
            raise PermissionDenied("This record belongs to another organization.")
        if individual:
            values["og_code"] = scope.org
        return

    if scope.department:
        check_department_write(model, values, scope)
    college = scope.college
    if not college and not (getattr(model, "college_policy", False) and scope.role == 2):
        raise PermissionDenied("Select a college before changing college records.")
    if "og_code" in values and values["og_code"] not in (None, "", scope.org):
        raise PermissionDenied("This record belongs to another organization.")
    if "college_id" in values and values["college_id"] not in (None, "", college):
        raise PermissionDenied("This record belongs to another college.")
    if individual:
        values["college_id"] = college
        if hasattr(model, "og_code"):
            values["og_code"] = scope.org


def check_instance(instance):
    from master.campus_masters import check_new_record_masters

    if not current_scope():
        return
    if instance._meta.label_lower == "adminauth.useradmin" and instance.role_code == "ORG_HR":
        scope = current_scope()
        if (scope.role != 2 or instance.og_code != scope.org or instance.role != 5
                or instance.college_id or instance.department_id):
            raise PermissionDenied("Only Organization Admin can manage organization HR accounts.")
        return
    values = {"college_id": getattr(instance, "college_id", None)}
    if hasattr(instance, "og_code"):
        values["og_code"] = instance.og_code
    scope = current_scope()
    check_new_record_masters(instance, scope)
    if scope.department:
        fields = {field for field in ("course_id", "course", "timetable_template_id", "faculty_id") if hasattr(instance, field)}
        check_department_write(type(instance), {field: getattr(instance, field) for field in fields}, scope)
    check_write(type(instance), values, individual=True)
    for key, value in values.items():
        setattr(instance, key, value)


class CollegeQuerySet(models.QuerySet):
    def update(self, **kwargs):
        check_write(self.model, kwargs)
        return super().update(**kwargs)

    def delete(self):
        check_write(self.model, {})
        return super().delete()

    def bulk_create(self, objs, *args, **kwargs):
        objs = list(objs)
        for record in objs:
            check_instance(record)
        return super().bulk_create(objs, *args, **kwargs)

    def bulk_update(self, objs, fields, *args, **kwargs):
        if current_scope() and {"college_id", "og_code"}.intersection(fields):
            raise ValidationError("College ownership cannot be changed in bulk.")
        return super().bulk_update(objs, fields, *args, **kwargs)


class CollegeManager(models.Manager.from_queryset(CollegeQuerySet)):
    def get_queryset(self):
        return scope_queryset(super().get_queryset())


def scope_queryset(queryset):
    scope = current_scope()
    if not scope:
        return queryset
    model = queryset.model
    if hasattr(model, "og_code"):
        queryset = queryset.filter(og_code=scope.org)
    if getattr(model, "college_policy", False) or (scope.college and not getattr(model, "org_shared", False)):
        condition = Q(college_id=scope.college)
        if model._meta.label_lower == "adminauth.useradmin" and scope.actor_id:
            condition |= Q(pk=scope.actor_id)
        queryset = queryset.filter(condition)
    return department_queryset(queryset, scope) if scope.department else queryset
