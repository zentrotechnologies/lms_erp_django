from django.db.models import Q

from usermanagement.models import Designation


def hr_designations(org):
    return Designation.objects.filter(
        Q(role_code__iexact="HR") | Q(role_name__iexact="HR") | Q(role_name__istartswith="Human Resource"),
        og_code=org, is_active=True, isActive=True,
    )


def is_hr(user):
    return bool(getattr(user, "role", None) == 5 and user.designation and
                hr_designations(user.og_code).filter(pk=user.designation).exists())


ORG_HR = "ORG_HR"


def is_org_hr(user):
    return getattr(user, "role_code", None) == ORG_HR and not user.college_id and is_hr(user)


def organization_hr_request(request, data):
    from helpers.college_scope import current_scope
    from rest_framework.exceptions import PermissionDenied, ValidationError

    if data.get("organization_hr") is not True:
        return False
    scope = current_scope()
    if not scope or scope.role != 2 or request.user.role != 2:
        raise PermissionDenied("Only Organization Admin can assign HR across all colleges.")
    designation = str(data.get("designation") or "")
    if not designation.isdecimal() or len(designation) > 18 or not hr_designations(scope.org).filter(pk=designation).exists():
        raise ValidationError({"msg": "Select an active HR designation."})
    if data.get("monthly_salary") not in (None, ""):
        raise ValidationError({"msg": "College payroll cannot be assigned to an organization HR login."})
    return True
