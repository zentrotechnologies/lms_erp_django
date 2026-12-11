from uuid import UUID

from django.db.models import Q
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from adminauth.models import UserAdmin
from adminauth.portal import PortalView, person_name
from candidate.models import Candidate
from course.models import FacultyCourseAllocation
from helpers.validations import CustomPagination
from master.models import College
from .models import StudentFeedback


class FeedbackFields(serializers.Serializer):
    category = serializers.ChoiceField(("TEACHER", "SYLLABUS", "CAMPUS"))
    faculty_id = serializers.UUIDField(required=False, allow_null=True)
    rating = serializers.IntegerField(min_value=1, max_value=5)
    comments = serializers.CharField(max_length=2000, required=False, allow_blank=True, default="")


class StudentFeedbackWorkspace(PortalView):
    def teachers(self, student):
        placement = (student.course_id, student.academic_year_id, student.class_group_id, student.semester_id)
        if not all(str(value or "").isascii() and str(value or "").isdecimal() for value in placement):
            return UserAdmin.objects.none()
        course, year, group, semester = map(int, placement)
        allocations = FacultyCourseAllocation.objects.filter(
            Q(class_id=group) | Q(class_id__isnull=True), Q(semester_id=semester) | Q(semester_id__isnull=True),
            course_id=course, academic_year_id=year, og_code=student.og_code,
            college_id=student.college_id, isActive=True,
        )
        teacher_ids = set()
        for value in allocations.values_list("faculty_id", flat=True):
            try:
                teacher_ids.add(UUID(str(value)))
            except ValueError:
                continue
        return UserAdmin.objects.filter(
            pk__in=teacher_ids,
            og_code=student.og_code, college_id=student.college_id, isActive=True, deactivate=False, role=5,
        ).order_by("first_name", "last_name")

    def get(self, request):
        user = request.user
        rows = StudentFeedback.objects.filter(og_code=user.og_code, isActive=True)
        teachers = []
        if isinstance(user, Candidate):
            rows = rows.filter(student_id=user.pk)
            teachers = [{"id": str(teacher.pk), "name": person_name(teacher)} for teacher in self.teachers(user)]
        elif isinstance(user, UserAdmin) and user.role in (2, 3):
            if user.role == 3:
                rows = rows.filter(college_id=user.college_id)
        else:
            raise PermissionDenied()
        if category := request.query_params.get("category"):
            rows = rows.filter(category=FeedbackFields().fields["category"].run_validation(category))
        paginator = CustomPagination()
        page = list(paginator.paginate_queryset(rows.order_by("-createdAt", "-id"), request, self))
        schools = {str(key): name for key, name in College.objects.filter(
            og_code=user.og_code,
        ).values_list("pk", "college_name")}
        staff = {member.pk: person_name(member) for member in UserAdmin.objects.filter(
            og_code=user.og_code, id__in={item.faculty_id for item in page if item.faculty_id},
        )}
        return Response({
            **paginator.get_paginated_response([{
                "id": item.pk, "category": item.category, "rating": item.rating, "comments": item.comments,
                "teacher": staff.get(item.faculty_id, ""), "college": schools.get(item.college_id, ""),
                "date": item.createdAt.date().isoformat(),
            } for item in page]),
            "teachers": teachers,
        })

    def post(self, request):
        student = request.user
        if not isinstance(student, Candidate) or not student.college_id:
            raise PermissionDenied("Only students with a college assignment can submit feedback.")
        fields = FeedbackFields(data=request.data)
        fields.is_valid(raise_exception=True)
        data = fields.validated_data
        if data["category"] == "TEACHER":
            if not data.get("faculty_id") or not self.teachers(student).filter(pk=data["faculty_id"]).exists():
                raise serializers.ValidationError({"msg": "Select a teacher assigned to your class."})
        else:
            data["faculty_id"] = None
        StudentFeedback.objects.create(
            **data, student_id=student.pk, og_code=student.og_code, college_id=student.college_id,
            course_id=student.course_id or "", academic_year_id=student.academic_year_id or "",
        )
        return Response({"n": 1, "msg": "Feedback submitted."}, status=201)
