from datetime import timedelta

from django.db.models import Count, DateField, Q
from django.db.models.functions import TruncWeek
from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response

from adminauth.models import UserAdmin
from adminauth.portal import PortalView, is_portal_admin
from attendance.models import CandidateAttendance
from candidate.models import Candidate
from course.models import LessonPlan, StudentSubjectAllocation
from course.workspace import visible_materials
from schedule.models import LectureEntry


class DashboardPeriod(serializers.Serializer):
    weeks = serializers.ChoiceField(choices=(4, 8, 12), default=8)


class DashboardStatistics(PortalView):
    def get(self, request):
        period = DashboardPeriod(data=request.query_params)
        period.is_valid(raise_exception=True)
        weeks = period.validated_data["weeks"]
        today = timezone.localdate()
        first_week = today - timedelta(days=today.weekday(), weeks=weeks - 1)
        week_dates = [first_week + timedelta(weeks=index) for index in range(weeks)]
        user = request.user
        materials = visible_materials(user).count()

        if isinstance(user, Candidate):
            data = self.student_data(user, first_week, today, week_dates)
        elif is_portal_admin(user) or user.role == 5:
            data = self.staff_data(user, first_week, today, week_dates)
        else:
            return Response({"n": 0, "msg": "Dashboard statistics are unavailable for this account."}, status=403)

        return Response({
            "n": 1,
            "data": {**data, "from_date": first_week.isoformat(), "to_date": today.isoformat(), "materials": materials},
        })

    def staff_data(self, user, start, today, week_dates):
        college_scope = is_portal_admin(user)
        org = user.og_code
        lectures = LectureEntry.objects.filter(
            lecture_date__range=(start, today), lecture_status="COMPLETED", isActive=True, og_code=org,
        )
        plans = LessonPlan.objects.filter(isActive=True, og_code=org)
        if not college_scope:
            lectures = lectures.filter(faculty_id=str(user.id))
            plans = plans.filter(prepared_by=str(user.id))

        counts = {
            record["week"]: record["value"]
            for record in lectures.order_by().annotate(week=TruncWeek("lecture_date", output_field=DateField()))
            .values("week").annotate(value=Count("id"))
        }
        plan_counts = {
            row["status"]: row["value"]
            for row in plans.order_by().values("status").annotate(value=Count("id"))
        }
        total_plans = sum(plan_counts.values())
        complete = plan_counts.get("COMPLETE", 0)
        incomplete = plan_counts.get("INCOMPLETE", 0)
        data = {
            "series": [{"week": week.isoformat(), "value": counts.get(week, 0)} for week in week_dates],
            "lecture_count": sum(counts.values()),
            "plan_progress": {"pending": total_plans - complete - incomplete, "incomplete": incomplete, "complete": complete},
            "plan_count": total_plans,
        }
        if college_scope:
            data.update(
                student_count=Candidate.objects.filter(isActive=True, og_code=org).count(),
                faculty_count=UserAdmin.objects.filter(role=5, isActive=True, deactivate=False, og_code=org).count(),
            )
        return data

    def student_data(self, user, start, today, week_dates):
        attendance = CandidateAttendance.objects.filter(
            Q(updatedAt__isnull=False) | Q(absent=False),
            candidate_id=str(user.id), isActive=True, og_code=user.og_code, attendance_date__range=(start, today),
        )
        weekly = {
            row["week"]: (row["present"], row["total"])
            for row in attendance.order_by().annotate(week=TruncWeek("attendance_date", output_field=DateField()))
            .values("week").annotate(present=Count("id", filter=Q(absent=False)), total=Count("id"))
        }
        present_count = sum(present for present, _ in weekly.values())
        marked_count = sum(total for _, total in weekly.values())
        subject_count = StudentSubjectAllocation.objects.filter(
            student_id=str(user.id), isActive=True, og_code=user.og_code, subject_id__isnull=False,
        ).order_by().values("subject_id").distinct().count()
        series = []
        for week in week_dates:
            present, total = weekly.get(week, (0, 0))
            series.append({
                "week": week.isoformat(), "value": round(present * 100 / total, 1) if total else None,
                "present": present, "total": total,
            })
        return {
            "series": series, "subject_count": subject_count,
            "attendance": {"present": present_count, "absent": marked_count - present_count, "marked": marked_count},
        }
