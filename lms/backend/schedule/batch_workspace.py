from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from adminauth.access_policy import department_courses, has_department_menu
from adminauth.portal import PortalView, is_portal_admin, person_name
from candidate.models import Candidate
from course.models import CourseClass
from master.models import AcademicYear, ClassGroup

from .models import PracticalBatch


class BatchScope(serializers.Serializer):
    academic_year_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    course_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    class_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    semester_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)


class BatchAssignment(serializers.Serializer):
    id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    student_ids = serializers.ListField(child=serializers.UUIDField(), max_length=5000)


class PracticalBatches(PortalView):
    def scope(self, request, payload, lock=False):
        admin = is_portal_admin(request.user)
        hod = has_department_menu(request.user, "/admin/practical-batches")
        if not (admin or hod) and (lock or getattr(request.user, "role", None) != 5 or payload.get("roster") == "1"):
            raise PermissionDenied()
        fields = BatchScope(data=payload)
        fields.is_valid(raise_exception=True)
        scope = {**fields.validated_data, "og_code": request.user.og_code}
        if hod and not admin and not department_courses(request.user).filter(pk=scope["course_id"]).exists():
            raise PermissionDenied("Select a course from your department.")
        groups = ClassGroup.objects.select_for_update() if lock else ClassGroup.objects.all()
        group = groups.filter(pk=scope["class_id"], og_code=scope["og_code"], isActive=True).first()
        if group is None or str(scope["semester_id"]) not in map(str, group.semester_ids or []):
            raise serializers.ValidationError({"msg": "Class does not match the selected semester."})
        if not CourseClass.objects.filter(
            course_id=scope["course_id"], class_id=group.id, og_code=scope["og_code"], isActive=True,
        ).exists():
            raise serializers.ValidationError({"msg": "Class does not belong to this course."})
        if not AcademicYear.objects.filter(pk=scope["academic_year_id"], og_code=scope["og_code"], isActive=True).exists():
            raise serializers.ValidationError({"msg": "Academic year not found."})
        return scope

    def students(self, scope):
        return Candidate.objects.filter(
            og_code=scope["og_code"], isActive=True, course_id=str(scope["course_id"]),
            academic_year_id=str(scope["academic_year_id"]), class_group_id=str(scope["class_id"]),
            semester_id=str(scope["semester_id"]),
        )

    def get(self, request):
        scope = self.scope(request, request.query_params)
        fields = ("id", "name", "student_ids") if is_portal_admin(request.user) or has_department_menu(request.user, "/admin/practical-batches") else ("id", "name")
        batches = list(PracticalBatch.objects.filter(**scope, isActive=True).order_by("name", "id").values(*fields))
        students = []
        if request.query_params.get("roster") == "1":
            students = [{"id": str(student.id), "name": person_name(student), "roll_number": student.roll_number}
                        for student in self.students(scope).order_by("first_name", "last_name", "id")]
        return Response({"n": 1, "data": {"batches": batches, "students": students}})

    @transaction.atomic
    def post(self, request):
        scope = self.scope(request, request.data, lock=True)
        batches = PracticalBatch.objects.filter(**scope, isActive=True)
        if "batch_count" in request.data:
            students = list(self.students(scope))
            count = serializers.IntegerField(min_value=1, max_value=min(500, len(students))).run_validation(request.data["batch_count"])
            groups = list(batches.order_by("name", "id"))
            if count < len(groups):
                raise serializers.ValidationError({"msg": "Choose at least the existing batch count to preserve assigned batches."})
            number = 1
            while len(groups) < count:
                name = f"Batch {number}"
                number += 1
                if not PracticalBatch.objects.filter(**scope, name__iexact=name).exists():
                    groups.append(PracticalBatch.objects.create(**scope, name=name, createdBy=str(request.user.id)))
            import re
            def roll(student):
                parts = re.split(r"(\d+)", str(student.roll_number or "").lower())
                return (not student.roll_number, [int(x) if x.isdigit() else x for x in parts], str(student.id))
            ordered = sorted(students, key=roll)
            for group in groups:
                group.student_ids = []
            for index, student in enumerate(ordered):
                groups[index * count // len(ordered)].student_ids.append(str(student.id))
            PracticalBatch.objects.bulk_update(groups, ["student_ids"])
            return Response({"n": 1, "msg": "Students divided evenly by roll number."})
        if "name" in request.data:
            name = serializers.CharField(max_length=100).run_validation(request.data.get("name"))
            if batches.filter(name__iexact=name).exists():
                raise serializers.ValidationError({"msg": "A batch with this name already exists."})
            item = PracticalBatch.objects.create(
                **scope, name=name, createdBy=str(request.user.id),
            )
            return Response({"n": 1, "msg": "Batch created.", "data": {"id": item.id}})
        assignments = serializers.ListField(child=BatchAssignment(), max_length=500).run_validation(request.data.get("assignments"))
        by_id = {entry["id"]: [str(student_id) for student_id in entry["student_ids"]] for entry in assignments}
        batch_ids = set(batches.values_list("id", flat=True))
        if len(by_id) != len(assignments) or batch_ids != set(by_id):
            raise serializers.ValidationError({"msg": "The batch list changed. Reload it before saving."})
        student_ids = [student_id for ids in by_id.values() for student_id in ids]
        if len(set(student_ids)) != len(student_ids):
            raise serializers.ValidationError({"msg": "Each student can be assigned to only one batch per semester."})
        if self.students(scope).filter(id__in=student_ids).count() != len(student_ids):
            raise serializers.ValidationError({"msg": "At least one student is outside this batch roster."})
        for batch in batches:
            batch.student_ids = by_id[batch.id]
            batch.updatedBy = str(request.user.id)
            batch.save(update_fields=["student_ids", "updatedBy"])
        return Response({"n": 1, "msg": "Practical batch assignments saved."})

