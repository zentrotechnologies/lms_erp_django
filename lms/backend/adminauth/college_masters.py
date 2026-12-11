from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response

from course.models import CourseClass
from helpers.college_scope import use_scope
from master.campus_masters import DIRECT_MASTERS, available_master_ids
from master.models import AcademicYear, CampusMasterAssignment, ClassGroup, Department, Semester, SharedCampusMaster

from .models import CollegeCourses, UserAdmin
from .portal import PortalView
from .organization_workspace import OrganizationWorkspace

LOCAL_MASTERS = {"class": ClassGroup, "department": Department}
KINDS = (*DIRECT_MASTERS, *LOCAL_MASTERS)
ID = serializers.IntegerField(min_value=1, max_value=2**63 - 1)


class SharedMasterFields(serializers.Serializer):
    kind = serializers.ChoiceField(("semester", *LOCAL_MASTERS))
    code = serializers.RegexField(r"^[A-Za-z0-9][A-Za-z0-9 ._-]*$", max_length=50, required=False)
    number = serializers.IntegerField(min_value=1, max_value=32767, required=False)
    name = serializers.CharField(max_length=150)
    semester_ids = serializers.ListField(child=ID, required=False, max_length=100)


class CampusAssignmentFields(serializers.Serializer):
    kind = serializers.ChoiceField(KINDS)
    shared_id = ID
    local_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1, required=False, allow_null=True)
    division = serializers.CharField(required=False, allow_blank=True, max_length=30)
    capacity = serializers.IntegerField(required=False, min_value=0, max_value=2147483647)
    course_id = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=2**31 - 1)
    confirmed = serializers.BooleanField(required=False, default=False)


class SharedMasterCatalog(PortalView):
    def get(self, request):
        user = request.user
        if not isinstance(user, UserAdmin) or user.role not in (2, 3):
            raise PermissionDenied("Administrator access is required.")
        shared = SharedCampusMaster.objects.filter(og_code=user.og_code, isActive=True).order_by("name", "id")
        return Response({"n": 1, "data": {
            kind: list(shared.filter(kind=kind).values("id", "code", "name", "semester_ids"))
            for kind in LOCAL_MASTERS
        }})


class OrganizationMasterCatalog(OrganizationWorkspace):
    def get(self, request):
        years = [{
            "id": year.pk, "name": year.academic_year_name or str(year.pk), "current": year.is_current,
        } for year in AcademicYear.objects.filter(og_code=self.org, isActive=True, status=True)
                 .order_by("-is_current", "-start_date", "-id")]
        semesters = list(Semester.objects.filter(isActive=True, status=True).order_by("semester_number", "id").values("id", name=F("semester_name")))
        shared = SharedCampusMaster.objects.filter(og_code=self.org, isActive=True).order_by("name", "id")
        catalog = {
            "academic-year": years, "semester": semesters,
            **{kind: list(shared.filter(kind=kind).values("id", "code", "name", "semester_ids")) for kind in LOCAL_MASTERS},
        }
        existing_classes = ClassGroup._base_manager.filter(
            og_code=self.org, isActive=True, status=True,
            college_id__in=[str(pk) for pk in self.colleges().values_list("pk", flat=True)],
        ).order_by("class_name", "division", "id").values("id", "class_name", "division", "semester_ids", "college_id")
        return Response({"n": 1, "data": catalog, "existing_classes": list(existing_classes)})

    def post(self, request):
        fields = SharedMasterFields(data=request.data)
        fields.is_valid(raise_exception=True)
        data = fields.validated_data
        if data["kind"] == "semester":
            number = data.get("number")
            if number is None or len(data["name"]) > 100:
                raise ValidationError({"msg": "Enter a semester number and a name of up to 100 characters."})
            if Semester.objects.filter(semester_number=number, semester_name__iexact=data["name"], isActive=True).exists():
                raise ValidationError({"msg": "This semester already exists in the shared catalog."})
            semester = Semester.objects.create(
                semester_number=number, semester_name=data["name"], createdBy=str(request.user.pk),
            )
            return Response({"n": 1, "msg": "Shared semester created.", "data": {"id": semester.pk}}, status=201)
        if not data.get("code"):
            raise ValidationError({"msg": "Enter a code for the shared master."})
        data["code"] = data["code"].upper()
        data.pop("number", None)
        semester_ids = list(dict.fromkeys(data.pop("semester_ids", [])))
        if data["kind"] == "class":
            if not semester_ids or Semester.objects.filter(pk__in=semester_ids, isActive=True, status=True).count() != len(semester_ids):
                raise ValidationError({"msg": "Select valid semesters for the shared class."})
        elif semester_ids:
            raise ValidationError({"msg": "Semesters apply to classes."})
        try:
            with transaction.atomic():
                master = SharedCampusMaster.objects.create(
                    **data, semester_ids=semester_ids, og_code=self.org, createdBy=str(request.user.pk),
                )
        except IntegrityError:
            raise ValidationError({"msg": "This shared master code is already in use."})
        return Response({"n": 1, "msg": "Shared master created.", "data": {"id": master.pk}}, status=201)


class OrganizationCollegeMasters(OrganizationWorkspace):
    def college(self, college_id, *, lock=False):
        colleges = self.colleges().select_for_update() if lock else self.colleges()
        college = colleges.filter(pk=college_id, status=True).first()
        if not college:
            raise NotFound("College not found.")
        return college

    def get(self, request, college_id):
        college = self.college(college_id)
        owned = {"og_code": self.org, "college_id": str(college.pk), "isActive": True}
        records = {
            "class": list(ClassGroup._base_manager.filter(**owned).order_by("class_name", "division", "id")
                          .values("id", "class_name", "division", "capacity", "semester_ids")),
            "department": list(Department._base_manager.filter(**owned).order_by("department_name", "id")
                               .values("id", "department_name", "department_code")),
        }
        assignments = list(CampusMasterAssignment.objects.filter(**owned).values("kind", "shared_id", "local_id"))
        return Response({"n": 1, "data": {"local": records, "assignments": assignments}})

    @transaction.atomic
    def post(self, request, college_id):
        college = self.college(college_id, lock=True)
        fields = CampusAssignmentFields(data=request.data)
        fields.is_valid(raise_exception=True)
        data = fields.validated_data
        college_id = str(college.pk)
        kind = data["kind"]
        shared_id = data["shared_id"]
        actor = str(request.user.pk)
        scope = {"og_code": self.org, "college_id": college_id}
        if kind in DIRECT_MASTERS:
            model = DIRECT_MASTERS[kind]
            catalog = model.objects.filter(pk=shared_id, isActive=True, status=True)
            if model is AcademicYear:
                catalog = catalog.filter(og_code=self.org)
            if not catalog.exists() or data.get("local_id") not in (None, shared_id):
                raise ValidationError({"msg": "Select a valid shared master."})
            local_id = shared_id
        else:
            if not data["confirmed"]:
                raise ValidationError({"msg": "Review and confirm the college record before saving."})
            shared = SharedCampusMaster.objects.filter(
                pk=shared_id, og_code=self.org, kind=kind, isActive=True,
            ).first()
            if not shared:
                raise ValidationError({"msg": "Select a shared master from this organization."})
            model = LOCAL_MASTERS[kind]
            local_id = data.get("local_id")
            if local_id:
                if not model._base_manager.filter(pk=local_id, **scope, isActive=True).exists():
                    raise ValidationError({"msg": "The existing record must belong to this college."})
            else:
                local_id = self.create_local(shared, scope, data, actor)
        CampusMasterAssignment.objects.update_or_create(
            **scope, kind=kind, local_id=local_id,
            defaults={"shared_id": shared_id, "isActive": True, "updatedBy": actor, "updatedAt": timezone.now()},
            create_defaults={"shared_id": shared_id, "isActive": True, "createdBy": actor},
        )
        if kind == "class" and (course_id := data.get("course_id")):
            if not CollegeCourses.objects.filter(**scope, course_id=course_id, isActive=True).exists():
                raise ValidationError({"msg": "Allot this course to the college first."})
            with use_scope(None):
                CourseClass.objects.get_or_create(
                    **scope, course_id=course_id, class_id=local_id, isActive=True,
                    defaults={"max_enrollment": data.get("capacity") or None, "createdBy": actor},
                )
        return Response({"n": 1, "msg": "College master mapping saved.", "data": {"local_id": local_id}})

    def create_local(self, shared, scope, data, actor):
        with use_scope(None):
            if shared.kind == "department":
                if Department.objects.filter(**scope, department_code__iexact=shared.code, isActive=True).exists():
                    raise ValidationError({"msg": "A department already uses this code. Select it from existing records."})
                return Department.objects.create(
                    **scope, department_name=shared.name, department_code=shared.code, createdBy=actor,
                ).pk
            division = data.get("division", "")
            existing = ClassGroup.objects.filter(
                **scope, class_name__iexact=shared.name, isActive=True,
            )
            existing = existing.filter(division__iexact=division) if division else existing.filter(Q(division="") | Q(division__isnull=True))
            if existing.exists():
                raise ValidationError({"msg": "This class and division already exist. Select the existing class."})
            allowed = available_master_ids(self.org, scope["college_id"], "semester")
            if allowed is not None and allowed.filter(shared_id__in=shared.semester_ids).count() != len(shared.semester_ids):
                raise ValidationError({"msg": "Assign the shared class's semesters to this college first."})
            return ClassGroup.objects.create(
                **scope, class_name=shared.name, division=division, capacity=data.get("capacity", 0),
                semester_ids=shared.semester_ids, createdBy=actor,
            ).pk

    @transaction.atomic
    def delete(self, request, college_id):
        college = self.college(college_id, lock=True)
        kind = serializers.ChoiceField(KINDS).run_validation(request.query_params.get("kind"))
        local_id = ID.run_validation(request.query_params.get("local_id"))
        changed = CampusMasterAssignment.objects.filter(
            og_code=self.org, college_id=str(college.pk), kind=kind, local_id=local_id, isActive=True,
        ).update(isActive=False, updatedBy=str(request.user.pk), updatedAt=timezone.now())
        if not changed:
            raise NotFound("College master mapping not found.")
        return Response({"n": 1, "msg": "Mapping removed. Existing records were kept."})
