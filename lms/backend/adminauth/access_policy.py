from dataclasses import replace

from rest_framework.exceptions import PermissionDenied

from helpers.college_scope import current_scope, department_course_ids, limit_department

ORG_ADMIN = 2
COLLEGE_ADMIN = 3
FACULTY = 5
PORTAL_GROUPS = frozenset({
    "ORG_ADMIN_PORTAL", "COLLEGE_ADMIN_PORTAL", "ADMIN_PORTAL",
    "FACULTY_PORTAL", "HOD_PORTAL", "STUDENT_PORTAL",
})
ORG_MENUS = frozenset({
    "/admin/student-admission", "/lms/course-management", "/organization/colleges",
})
ORG_USER_APIS = frozenset({
    "add-admin", "add-oraganisation", "add-college", "update-college", "delete-college",
    "add-faculty", "faculty-list", "update-faculty", "delete-faculty", "user-details",
    "delete-user-documents", "user-upload-docs", "user-upload-documents", "delete-document",
})
ADMISSION_APIS = frozenset({
    "add-admission", "update-admission", "delete-admission", "admission-list",
    "admission-details", "admissions", "student-promotion",
})
COURSE_MASTER_APIS = frozenset(
    f"{action}-{catalog}"
    for catalog in ("course", "subject")
    for action in ("add", "update", "delete", "activate", "deactivate")
)
HOD_MENUS = frozenset({
    "/admin/lecture-register", "/admin/leave-management", "/admin/lesson-plans", "/lms/staff-lecture-report",
    "/lms/reports", "/lms/staff-allocations", "/lms/allocations",
    "/lms/lecture-time-table", "/admin/practical-batches",
})
DEPARTMENT_APIS = {
    "course": {
        "get-department-staff-list": ("/lms/staff-allocations",),
        "allocate-subjects-to-faculty": ("/lms/staff-allocations",),
        "get-allocated-subjects-of-faculty": ("/lms/staff-allocations", "/lms/lecture-time-table"),
        "faculty-subject-allocation-status": ("/lms/staff-allocations",),
        "allocate-subjects-to-student": ("/lms/allocations",),
        "remove-subject-from-student": ("/lms/allocations",),
    },
    "candidate": {"get-course-student-list": ("/lms/allocations",)},
    "schedule": {
        endpoint: ("/lms/lecture-time-table",)
        for endpoint in (
            "timetable-template-list", "timetable-by-filters", "slot-edit", "slot-details",
            "template-delete", "template-details", "add-template", "template-validity",
            "faculty-dropdown", "available-faculty-by-subjects",
        )
    },
}


def organization_menu(path):
    path = (path or "").strip().lower().rstrip("/")
    return (
        path in ORG_MENUS or path.startswith(("/masters/", "/organization/"))
        or path.startswith("/user-management/") and path != "/user-management/staff-attendance"
    )


def menu_available_to_designation(path, code):
    path = (path or "").strip().lower().rstrip("/")
    if code == "HOD_PORTAL":
        return path in HOD_MENUS
    if organization_menu(path):
        return code == "ORG_ADMIN_PORTAL"
    return bool(path)


def require_workspace_role(request, user):
    scope = current_scope()
    if not scope or user.role == ORG_ADMIN:
        return
    parts = request.path_info.strip("/").lower().split("/")
    if len(parts) < 3 or parts[0] != "api":
        return
    _, module, endpoint, *detail = parts
    restricted = (
        module == "usermanagement" and endpoint not in ("designations", "designation-list", "parent-login", "parent-logout")
        or module == "adminauth" and endpoint in ORG_USER_APIS
        or module == "candidate" and endpoint in ADMISSION_APIS
        or module == "course" and endpoint in COURSE_MASTER_APIS
        or module == "master" and endpoint.startswith(("add-", "update-", "delete-", "change-", "set-"))
        or module == "attendance" and endpoint == "staff-payroll"
        or module == "reports" and endpoint == "academic" and detail in (["salary"], ["admissions"])
        or module == "enrollments"
    )
    if restricted:
        raise PermissionDenied("Organization Admin access is required.")
    if paths := DEPARTMENT_APIS.get(module, {}).get(endpoint):
        if user.role == COLLEGE_ADMIN:
            return
        if not any(has_department_menu(user, path) for path in paths):
            raise PermissionDenied("Access to this college or department workspace is required.")
        limit_department(user.department_id)


def department_head(user):
    from master.models import Department

    if getattr(user, "role", None) != FACULTY or not getattr(user, "department_id", None):
        return False
    scope = current_scope()
    if user.faculty_sub_role != "HOD":
        return False
    if not scope:
        return True
    return Department.objects.filter(
        pk=user.department_id, og_code=user.og_code, isActive=True, status=True,
    ).exists()


def department_courses(user):
    from course.models import Course

    scope = current_scope()
    if scope:
        return department_course_ids(replace(scope, department=user.department_id))
    return Course.objects.filter(
        department_id=user.department_id, og_code=user.og_code, isActive=True,
    ).values("pk")


def department_staff(user):
    from adminauth.models import UserAdmin

    return UserAdmin.objects.filter(
        department_id=user.department_id, og_code=user.og_code,
        isActive=True, deactivate=False, role=FACULTY,
    )


def has_department_menu(user, path):
    from adminauth.navigation import has_portal_menu

    return department_head(user) and (not current_scope() or has_portal_menu(user, path))
