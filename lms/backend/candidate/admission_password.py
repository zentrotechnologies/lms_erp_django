from django.core.exceptions import ValidationError
from django.db import transaction
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response

from adminauth.portal import (
    ChangeThrottle, PasswordFields, PortalView, is_portal_admin, password_error, save_password,
)

from .models import AdmissionApplication, Candidate


class ResetAdmissionPassword(PortalView):
    throttle_classes = [ChangeThrottle]

    @transaction.atomic
    def post(self, request, application_id):
        if not is_portal_admin(request.user):
            raise PermissionDenied()
        fields = PasswordFields(data=request.data)
        fields.is_valid(raise_exception=True)
        org = request.user.og_code
        application = get_object_or_404(AdmissionApplication, pk=application_id, isActive=True, og_code=org)
        students = Candidate.objects.select_for_update().filter(isActive=True, og_code=org)
        if request.user.college_id:
            students = students.filter(college_id=request.user.college_id)
        try:
            student = students.filter(pk=application.candidate_id).first()
        except (TypeError, ValueError, ValidationError):
            student = None
        if student is None:
            raise NotFound("The student account could not be found.")
        password = fields.validated_data["new_password"]
        if error := password_error(password, student):
            return Response({"n": 0, "msg": error}, status=400)
        save_password(student, password, require_change=True)
        return Response({"n": 1, "msg": "Student password reset. The student must change it at the next sign-in."})
