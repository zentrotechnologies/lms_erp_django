from datetime import timedelta

from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from adminauth.portal import PortalView
from candidate.models import Candidate
from course.models import Subject

from .models import CandidateAttendance


def marked_student_attendance(student):
    return CandidateAttendance.objects.filter(
        Q(updatedAt__isnull=False) | Q(absent=False),
        candidate_id=str(student.id), og_code=student.og_code, isActive=True,
    )


class StudentAttendancePeriod(serializers.Serializer):
    from_date = serializers.DateField(required=False)
    to_date = serializers.DateField(required=False)

    def validate(self, values):
        today = timezone.localdate()
        end = values.get("to_date", today)
        start = values.get("from_date", end.replace(day=1))
        if start > end or end > today or end - start > timedelta(days=365):
            raise serializers.ValidationError("Select an ordered date range of up to 366 days ending today or earlier.")
        return {"from_date": start, "to_date": end}


class StudentAttendanceReport(PortalView):
    def get(self, request):
        if not isinstance(request.user, Candidate):
            raise PermissionDenied()
        period = StudentAttendancePeriod(data=request.query_params)
        period.is_valid(raise_exception=True)
        start, end = period.validated_data.values()
        rows = list(marked_student_attendance(request.user).filter(attendance_date__range=(start, end))
                    .order_by().values("subject_id").annotate(
                        marked=Count("id"), present=Count("id", filter=Q(absent=False)),
                    ))
        subject_ids = [row["subject_id"] for row in rows if str(row["subject_id"]).isascii() and str(row["subject_id"]).isdecimal()]
        subjects = {str(subject.id): subject for subject in Subject.objects.filter(pk__in=subject_ids, og_code=request.user.og_code)}
        for row in rows:
            subject = subjects.get(row["subject_id"])
            row["subject"] = subject.subject_name if subject else "Unknown subject"
            row["code"] = subject.subject_code if subject else ""
            row["absent"] = row["marked"] - row["present"]
            row["percentage"] = round(row["present"] * 100 / row["marked"], 1)
        present = sum(row["present"] for row in rows)
        marked = sum(row["marked"] for row in rows)
        return Response({"n": 1, "data": {
            "from_date": start, "to_date": end,
            "present": present, "absent": marked - present, "marked": marked,
            "percentage": round(present * 100 / marked, 1) if marked else None,
            "subjects": sorted(rows, key=lambda row: (row["subject"], row["code"] or "")),
        }})
