from rest_framework.response import Response

from adminauth.hr import is_hr, is_org_hr
from adminauth.access_policy import HOD_MENUS, college_admin_master_or_employee, department_head, organization_menu
from helpers.college_scope import current_scope

from adminauth.models import MenuDetails, Permissions, UserAdmin
from adminauth.portal import PortalView, is_portal_admin, is_teaching_staff
from adminauth.serializers import MenuDetailsSerializer
from candidate.models import Candidate
from usermanagement.models import Designation
from master.models import OrganizationCollegeSettings


def available_designations(user):
    return Designation.objects.filter(og_code=user.og_code, isActive=True, is_active=True)


def designation_for_navigation(user):
    if not getattr(user, "og_code", None):
        return None
    designations = available_designations(user)
    if isinstance(user, Candidate):
        return designations.filter(role_code__iexact="STUDENT_PORTAL").first()
    if isinstance(user, UserAdmin):
        if user.role in (2, 3) and OrganizationCollegeSettings.objects.filter(pk=user.og_code, enabled=True).exists():
            code = "ORG_ADMIN_PORTAL" if user.role == 2 else "COLLEGE_ADMIN_PORTAL"
            return designations.filter(role_code__iexact=code).first()
        assigned = designations.filter(id=user.designation).first()
        if assigned is None and user.role == 5 and OrganizationCollegeSettings.objects.filter(pk=user.og_code, enabled=True).exists():
            return designations.filter(role_code__iexact="FACULTY_PORTAL").first()
        if assigned is None and is_portal_admin(user):
            return designations.filter(role_code__iexact="ADMIN_PORTAL").first()
        return assigned
    return None


def granted_menu_items(user):
    designation = designation_for_navigation(user)
    scope = current_scope()
    multi_college = bool(scope) or OrganizationCollegeSettings.objects.filter(pk=getattr(user, "og_code", None), enabled=True).exists()
    role = 6 if isinstance(user, Candidate) else user.role
    hr = is_hr(user)
    hod = department_head(user) if multi_college and role == 5 and not hr else False
    group_ids = [designation.id] if designation else []
    hod_group = None
    if hod:
        hod_group = available_designations(user).filter(role_code__iexact="HOD_PORTAL").first()

    menus = list(MenuDetails.objects.filter(isActive=True).order_by("sort_order", "id"))
    by_id = {menu.id: menu for menu in menus}
    grants = set(Permissions.objects.filter(role_id__in=group_ids, isActive=True).values_list("menu_id", flat=True))
    if hod_group:
        grants.update(
            menu_id for menu_id in Permissions.objects.filter(role_id=hod_group.id, isActive=True).values_list("menu_id", flat=True)
            if menu_id in by_id and (by_id[menu_id].menu_path or "").strip().lower().rstrip("/") in HOD_MENUS
        )
    if multi_college and role != 2:
        grants = {
            menu_id for menu_id in grants if menu_id in by_id
            and (not organization_menu(by_id[menu_id].menu_path) or
                 role == 3 and college_admin_master_or_employee(by_id[menu_id].menu_path))
            and (role == 3 or (by_id[menu_id].menu_path or "").strip().lower().rstrip("/") not in HOD_MENUS
                 or hod or (hr and (by_id[menu_id].menu_path or "").strip().lower().rstrip("/") == "/admin/leave-management"))
        }
    grants = {
        menu_id for menu_id in grants
        if menu_id in by_id and (by_id[menu_id].menu_path or "").strip().lower().rstrip("/") != "/lms/course-management"
    }
    if role not in (3, 6):
        grants = {pk for pk in grants if by_id[pk].menu_path != "/my-links/complaint-box"}
    if role == 5 and not is_teaching_staff(user):
        grants = {pk for pk in grants if by_id[pk].menu_path != "/lms/online-exams"}
    if is_org_hr(user):
        grants = {pk for pk in grants if (by_id[pk].menu_path or "").strip().lower().rstrip("/") in {
            "/dashboard", "/admin/leave-management", "/my-links/profile", "/my-links/change-password",
        }}
    visible = set()
    for menu_id in grants:
        chain = set()
        current = by_id.get(menu_id)
        while current and current.id not in chain:
            chain.add(current.id)
            if current.parent_id in (0, 555):
                visible.update(chain)
                break
            current = by_id.get(current.parent_id)

    # Ancestors supply grouping. Their routes still require an explicit grant.
    data = MenuDetailsSerializer([menu for menu in menus if menu.id in visible], many=True).data
    for item in data:
        if item["id"] not in grants:
            item["menu_path"] = None
    return data


def has_portal_menu(user, path):
    return any((item["menu_path"] or "").strip().lower().rstrip("/") == path for item in granted_menu_items(user))


def can_manage_menu_permissions(user):
    if not is_portal_admin(user):
        return False
    if OrganizationCollegeSettings.objects.filter(pk=user.og_code, enabled=True).exists() and user.role != 2:
        return False
    return any(
        (item["menu_path"] or "").strip().rstrip("/") == "/user-management/permissions"
        for item in granted_menu_items(user)
    )


class MyMenu(PortalView):
    def get(self, request):
        return Response({"n": 1, "data": granted_menu_items(request.user)})
