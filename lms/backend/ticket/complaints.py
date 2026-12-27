from django.db import transaction
from django.utils import timezone
from rest_framework import serializers as s
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response

from adminauth.models import UserAdmin
from adminauth.navigation import has_portal_menu
from adminauth.portal import PortalView, person_name
from candidate.models import Candidate
from .models import Complaint


class Submission(s.Serializer):
    category = s.ChoiceField(choices=["Academic", "Facilities", "Fees", "Conduct", "Other"])
    subject = s.CharField(max_length=160)
    description = s.CharField(max_length=5000)


class Reply(s.Serializer):
    id = s.IntegerField(min_value=1, max_value=2**63-1)
    message = s.CharField(max_length=3000)
    status = s.ChoiceField(choices=["Open", "In progress", "Resolved"], required=False)


class ComplaintBox(PortalView):
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        user = request.user
        self.student = isinstance(user, Candidate)
        if not self.student and not (isinstance(user, UserAdmin) and user.role == 3):
            raise PermissionDenied()
        if not user.college_id or not has_portal_menu(user, "/my-links/complaint-box"):
            raise PermissionDenied("A college assignment and Complaint Box access are required.")
        self.rows = Complaint.objects.filter(og_code=user.og_code, college_id=user.college_id)
        if self.student:
            self.rows = self.rows.filter(author_id=user.pk)

    def get(self, request):
        return Response({"student": self.student, "data": list(self.rows.order_by("-updated").values(
            "id", "author_name", "category", "subject", "description", "status", "created", "updated", "history"))})

    @transaction.atomic
    def post(self, request):
        user = request.user
        name = (person_name(user) or user.email or "Student")[:255]
        if "id" not in request.data:
            if not self.student:
                raise PermissionDenied("Only students can submit complaints.")
            fields = Submission(data=request.data)
            fields.is_valid(raise_exception=True)
            row = Complaint.objects.create(og_code=user.og_code, college_id=user.college_id,
                author_id=user.pk, author_kind="student", author_name=name, **fields.validated_data)
            return Response({"id": row.pk}, status=201)
        fields = Reply(data=request.data)
        fields.is_valid(raise_exception=True)
        values = fields.validated_data
        row = self.rows.select_for_update().filter(pk=values["id"]).first()
        if not row:
            raise NotFound()
        if self.student and "status" in values:
            raise PermissionDenied("Only the college admin can change the status.")
        if self.student and row.status == "Resolved":
            raise PermissionDenied("This complaint has been resolved.")
        row.status = values.get("status", row.status)
        row.history.append(dict(author=name, role="Student" if self.student else "College admin",
                                message=values["message"], date=timezone.now().isoformat(), status=row.status))
        row.save(update_fields=["history", "status", "updated"])
        return Response({"id": row.pk})
