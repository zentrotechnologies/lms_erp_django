import logging
from smtplib import SMTPException
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Q
from rest_framework import permissions, serializers
from rest_framework.authentication import BaseAuthentication
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle
from rest_framework.views import APIView

from adminauth.jwt import UserAdminJWTAuthentication
from adminauth.models import UserAdmin, UserAdminToken
from candidate.jwt import CandidateJWTAuthentication
from candidate.models import Candidate, CandidateToken
from helpers.college_scope import use_scope
from usermanagement.models import Designation

ADMIN_ROLES = (1, 2, 3, 4)
RESET_SALT = "lms.portal.password-reset"
RESET_MAX_AGE = 30 * 60
logger = logging.getLogger(__name__)


def is_portal_admin(user):
    return isinstance(user, UserAdmin) and user.role in ADMIN_ROLES


def person_name(user):
    names = [getattr(user, field, None) for field in ("first_name", "middle_name", "last_name")]
    return " ".join(filter(None, names)) or getattr(user, "name", None) or user.username or ""


def is_teaching_staff(user, designation=None):
    if not isinstance(user, UserAdmin) or user.role != 5:
        return False
    from .hr import is_hr
    if is_hr(user):
        return False
    if user.faculty_sub_role in ("TEACHER", "HOD"):
        return True
    if user.faculty_sub_role == "STAFF":
        return False
    work_category = (user.work_category or "").strip().casefold()
    if work_category == "teaching":
        return True
    if work_category == "non-teaching":
        return False
    if designation is None and user.designation:
        designation = Designation.objects.filter(
            id=user.designation, og_code=user.og_code, is_active=True, isActive=True,
        ).first()
    if designation is None:
        return False
    labels = {str(label).strip().lower() for label in (designation.role_code, designation.role_name)}
    return bool(labels & {"teaching", "teaching staff", "teacher", "faculty", "professor", "assistant professor",
                          "associate professor", "lecturer", "hod"})


class PortalAuthentication(BaseAuthentication):
    allow_password_change = False

    def authenticate(self, request):
        result = UserAdminJWTAuthentication().authenticate(request)
        if result is None:
            result = CandidateJWTAuthentication(allow_password_change=self.allow_password_change).authenticate(request)
        if result is None:
            return None
        user, _ = result
        if not user.isActive or getattr(user, "deactivate", False) or not user.og_code:
            return None
        return result

    def authenticate_header(self, request):
        return "Bearer"


class PortalPasswordChangeAuthentication(PortalAuthentication):
    allow_password_change = True


class PortalView(APIView):
    authentication_classes = [PortalAuthentication]
    permission_classes = [permissions.IsAuthenticated]


class SelfProfile(PortalView):
    def get(self, request):
        user = request.user
        student = isinstance(user, Candidate)
        data = {
            "name": person_name(user),
            "username": user.username,
            "email": user.email,
            "phone": user.mobilenumber,
            "role": "Student" if student else "Admin" if is_portal_admin(user) else "Faculty",
        }
        if student:
            from course.models import Course
            from master.models import AcademicYear, ClassGroup, Semester

            lookups = (
                ("academic_year", AcademicYear, user.academic_year_id, "academic_year_name", {"og_code": user.og_code}),
                ("course", Course, user.course_id, "course_name", {"og_code": user.og_code}),
                ("class_name", ClassGroup, user.class_group_id, "class_name", {"og_code": user.og_code}),
                ("semester", Semester, user.semester_id, "semester_name", {}),
            )
            for field, model, key, name, scope in lookups:
                data[field] = model.objects.filter(pk=key, **scope).values_list(name, flat=True).first() if str(key).isdigit() else None
            data.update(roll_number=user.roll_number, admission_number=user.admission_number)
        else:
            from master.models import Department

            department = Department.objects.filter(
                pk=user.department_id, og_code=user.og_code, isActive=True,
            ).values_list("department_name", flat=True).first() if user.department_id else None
            designation = Designation.objects.filter(
                id=user.designation, og_code=user.og_code, isActive=True, is_active=True
            ).first()
            data.update(
                designation=designation.role_name if designation else None,
                employee_code=user.employee_code,
                official_email=user.official_email,
                department=department, work_group=user.work_group, work_category=user.work_category,
                employment_type=user.employment_type, joining_date=user.joining_date,
                is_teaching=is_teaching_staff(user, designation),
            )
        return Response({"n": 1, "data": data})


class PortalFaculty(PortalView):
    def get(self, request):
        from adminauth.access_policy import department_staff, has_department_menu

        if not is_portal_admin(request.user):
            allowed = any(has_department_menu(request.user, path) for path in (
                "/admin/lecture-register", "/admin/lesson-plans", "/lms/reports",
            ))
            if allowed:
                faculty = department_staff(request.user).order_by("first_name", "last_name", "id")
                return Response({"n": 1, "data": [{"id": str(user.id), "name": person_name(user)} for user in faculty]})
            return Response({"n": 0, "msg": "Administrator access required."}, status=403)
        roles = (*ADMIN_ROLES, 5) if request.query_params.get("include_staff") == "1" else (5,)
        faculty = UserAdmin.objects.filter(
            og_code=request.user.og_code, role__in=roles, isActive=True, deactivate=False,
        ).order_by("first_name", "last_name", "id")
        return Response({"n": 1, "data": [{"id": str(user.id), "name": person_name(user)} for user in faculty]})


class PasswordFields(serializers.Serializer):
    new_password = serializers.CharField(min_length=8, max_length=128, trim_whitespace=False, write_only=True)


class ChangePasswordFields(PasswordFields):
    current_password = serializers.CharField(max_length=128, trim_whitespace=False, write_only=True)


class ResetRequestFields(serializers.Serializer):
    email = serializers.EmailField()
    role = serializers.ChoiceField(choices=("admin", "faculty", "student"))


class ResetConfirmFields(PasswordFields):
    code = serializers.CharField(max_length=512, write_only=True)


class ResetThrottle(AnonRateThrottle):
    rate = "8/hour"
    scope = "portal_password_reset"


class ChangeThrottle(UserRateThrottle):
    rate = "10/hour"
    scope = "portal_password_change"


def password_error(password, user):
    if user.check_password(password):
        return "Choose a password different from your current password."
    try:
        validate_password(password, user)
    except ValidationError as error:
        return " ".join(error.messages)
    return None


def save_password(user, password, *, require_change=False):
    user.set_password(password)
    fields = ["password"]
    student = isinstance(user, Candidate)
    if student:
        user.must_change_password = require_change
        fields.append("must_change_password")
    with use_scope(None):
        user.save(update_fields=fields)
    tokens = CandidateToken if student else UserAdminToken
    tokens.objects.filter(user_id=user.id, isActive=True).update(isActive=False)


class PortalChangePassword(PortalView):
    authentication_classes = [PortalPasswordChangeAuthentication]
    throttle_classes = [ChangeThrottle]

    def post(self, request):
        fields = ChangePasswordFields(data=request.data)
        fields.is_valid(raise_exception=True)
        values = fields.validated_data
        with transaction.atomic():
            user = type(request.user).objects.select_for_update().get(pk=request.user.pk)
            if not user.check_password(values["current_password"]):
                return Response({"n": 0, "msg": "Your current password is incorrect."}, status=400)
            error = password_error(values["new_password"], user)
            if error:
                return Response({"n": 0, "msg": error}, status=400)
            save_password(user, values["new_password"])
        return Response({"n": 1, "msg": "Password changed. Sign in with your new password."})


class PortalResetRequest(APIView):
    authentication_classes = []
    permission_classes = [permissions.AllowAny]
    throttle_classes = [ResetThrottle]

    def post(self, request):
        fields = ResetRequestFields(data=request.data)
        fields.is_valid(raise_exception=True)
        email, role = fields.validated_data["email"], fields.validated_data["role"]
        model = Candidate if role == "student" else UserAdmin
        users = model.objects.filter(email__iexact=email, isActive=True)
        if model == UserAdmin:
            users = users.filter(role__in=ADMIN_ROLES if role == "admin" else (5,), deactivate=False)
        users = list(users[:2])
        if len(users) == 1 and users[0].has_usable_password():
            user = users[0]
            code = signing.dumps({
                "id": str(user.id), "student": role == "student", "token": default_token_generator.make_token(user),
            }, salt=RESET_SALT)
            portal_url = getattr(settings, "LMS_PORTAL_URL", "").rstrip("/")
            instructions = (
                f"Open {portal_url}/auth/reset-password#{urlencode({'code': code})}\n\n"
                if portal_url else "Open Forgot your Password? on the sign-in screen and use the reset code below.\n\n"
            )
            try:
                send_mail(
                    "Reset your college portal password",
                    f"{instructions}Reset code: {code}\n\nThis code expires in 30 minutes. If you did not request it, ignore this message.",
                    settings.DEFAULT_FROM_EMAIL, [user.email],
                )
            except (OSError, SMTPException):
                logger.error("Could not deliver a college portal password reset email.")
        return Response({"n": 1, "msg": "If the email matches an active account for that role, a reset code will be sent."})


class PortalResetConfirm(APIView):
    authentication_classes = []
    permission_classes = [permissions.AllowAny]
    throttle_classes = [ResetThrottle]

    def post(self, request):
        fields = ResetConfirmFields(data=request.data)
        fields.is_valid(raise_exception=True)
        values = fields.validated_data
        invalid = {"n": 0, "msg": "This reset code is invalid or expired. Request a new one."}
        try:
            claims = signing.loads(values["code"], salt=RESET_SALT, max_age=RESET_MAX_AGE)
        except signing.BadSignature:
            return Response(invalid, status=400)
        model = Candidate if claims["student"] else UserAdmin
        with transaction.atomic():
            user = model.objects.select_for_update().filter(pk=claims["id"], isActive=True).first()
            if not user or getattr(user, "deactivate", False) or not default_token_generator.check_token(user, claims["token"]):
                return Response(invalid, status=400)
            error = password_error(values["new_password"], user)
            if error:
                return Response({"n": 0, "msg": error}, status=400)
            save_password(user, values["new_password"])
        return Response({"n": 1, "msg": "Password reset. Sign in with your new password."})
