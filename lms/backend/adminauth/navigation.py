from rest_framework.response import Response

from adminauth.models import MenuDetails, Permissions, UserAdmin
from adminauth.portal import PortalView, is_portal_admin
from adminauth.serializers import MenuDetailsSerializer
from candidate.models import Candidate
from usermanagement.models import Designation


def available_designations(user):
    return Designation.objects.filter(og_code=user.og_code, isActive=True, is_active=True)


def designation_for_navigation(user):
    if not getattr(user, "og_code", None):
        return None
    designations = available_designations(user)
    if isinstance(user, Candidate):
        return designations.filter(role_code__iexact="STUDENT_PORTAL").first()
    if isinstance(user, UserAdmin):
        assigned = designations.filter(id=user.designation).first()
        if assigned is None and is_portal_admin(user):
            return designations.filter(role_code__iexact="ADMIN_PORTAL").first()
        return assigned
    return None


def granted_menu_items(user):
    designation = designation_for_navigation(user)
    if designation is None:
        return []

    menus = list(MenuDetails.objects.filter(isActive=True).order_by("sort_order", "id"))
    by_id = {menu.id: menu for menu in menus}
    grants = set(Permissions.objects.filter(role_id=designation.id, isActive=True).values_list("menu_id", flat=True))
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


def can_manage_menu_permissions(user):
    return is_portal_admin(user) and any(
        (item["menu_path"] or "").strip().rstrip("/") == "/user-management/permissions"
        for item in granted_menu_items(user)
    )


class MyMenu(PortalView):
    def get(self, request):
        return Response({"n": 1, "data": granted_menu_items(request.user)})
