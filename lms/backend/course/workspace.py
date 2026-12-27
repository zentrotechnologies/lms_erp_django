from django.db import transaction
from django.db.models import CharField, Exists, OuterRef, Q, Value
from django.db.models.functions import Cast, Replace
from django.http import FileResponse
from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response

from adminauth.models import PortalNotification
from adminauth.portal import PortalView, is_portal_admin
from candidate.models import Candidate
from helpers.validations import CustomPagination
from master.models import AcademicYear, ClassGroup, Semester


from .models import StudyMaterial, StudyMaterialItem, StudentSubjectAllocation, Subject, Course


def visible_materials(user):
    materials = StudyMaterial.objects.filter(isActive=True, og_code=user.og_code)
    if is_portal_admin(user):
        return materials
    if not isinstance(user, Candidate):
        return materials.filter(faculty_id=str(user.id)) if user.role == 5 else materials.none()

    assignments = StudentSubjectAllocation.objects.filter(
        student_id=str(user.id), isActive=True, og_code=user.og_code,
        academic_year_id=OuterRef("academic_year_id"), course_id=OuterRef("course_id"),
        class_id=OuterRef("class_id"), semester_id=OuterRef("semester_id"), subject_id=OuterRef("subject_id"),
    )
    return materials.filter(
        Exists(assignments),
        is_published=True, visibility__in=("ALL", "STUDENT", "CLASS"),
    )


MATERIAL_SCOPE = {
    "academic_year_id": (AcademicYear, "academic_year_name"),
    "course_id": (Course, "course_name"),
    "class_id": (ClassGroup, "class_name"),
    "semester_id": (Semester, "semester_name"),
    "subject_id": (Subject, "subject_name"),
}


def notify_material_published(material):
    if material.visibility not in ("ALL", "STUDENT", "CLASS"):
        return
    scope = {"og_code": material.og_code, "college_id": material.college_id}
    allocations = StudentSubjectAllocation._base_manager.filter(
        **scope, isActive=True, **{key: getattr(material, key) for key in MATERIAL_SCOPE},
    )
    # UUID storage differs between PostgreSQL and SQLite. Allocations keep IDs as text.
    assigned = allocations.order_by().annotate(student_key=Replace("student_id", Value("-"), Value("")))
    recipients = Candidate._base_manager.filter(**scope, isActive=True).annotate(
        student_key=Replace(Cast("pk", CharField()), Value("-"), Value("")),
    ).filter(student_key__in=assigned.values("student_key")).values_list("pk", flat=True)
    PortalNotification.objects.bulk_create([
        PortalNotification(
            **scope, recipient_id=student_id, recipient_kind="student", destination="materials",
            title="New study material", message="Open Study Materials to see resources for your assigned subjects.",
        )
        for student_id in recipients
    ], batch_size=500)


class StudyMaterialLibrary(PortalView):
    def get(self, request):
        materials = visible_materials(request.user).order_by("-createdAt", "-id")
        options = {}
        if request.query_params.get("options") == "1":
            for key, (model, label_field) in MATERIAL_SCOPE.items():
                choices = model.objects.filter(pk__in=materials.order_by().values(key)).order_by(label_field, "pk")
                fields = ("id", label_field, "subject_code") if model is Subject else ("id", label_field, "division") if model is ClassGroup else ("id", label_field)
                options[key] = [
                    {"id": row[0], "label": " · ".join(str(value) for value in (row[2], row[1]) if value)
                     if model is Subject else " ".join(str(value) for value in row[1:] if value)}
                    for row in choices.values_list(*fields)
                ]

        integer = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
        for key in (*MATERIAL_SCOPE, "lecture_entry_id"):
            if value := request.query_params.get(key):
                materials = materials.filter(**{key: integer.run_validation(value)})
        if material_type := request.query_params.get("material_type"):
            material_type = serializers.ChoiceField(("FILE", "LINK", "TEXT")).run_validation(material_type)
            materials = materials.filter(Exists(StudyMaterialItem.objects.filter(
                study_material_id=OuterRef("pk"), material_type=material_type, isActive=True,
            )))
        search = request.query_params.get("search", "").strip()[:150]
        if search:
            subjects = Subject.objects.filter(Q(subject_name__icontains=search) | Q(subject_code__icontains=search), og_code=request.user.og_code)
            materials = materials.filter(
                Q(title__icontains=search) | Q(description__icontains=search) | Q(subject_id__in=subjects.values("id"))
            )

        paginator = CustomPagination()
        page = list(paginator.paginate_queryset(materials, request, self))
        subject_names = dict(Subject.objects.filter(
            id__in={material.subject_id for material in page}, og_code=request.user.og_code,
        ).values_list("id", "subject_name"))

        items_by_material = {}
        items = StudyMaterialItem.objects.filter(
            study_material_id__in=[material.id for material in page], isActive=True,
        ).order_by("id")
        for item in items:
            items_by_material.setdefault(item.study_material_id, []).append({
                "id": item.id, "label": item.material_label, "type": item.material_type,
                "file_name": item.original_file_name, "text": item.material_text, "link": item.material_link,
            })

        result = [{
            "id": material.id, "title": material.title, "description": material.description,
            "subject": subject_names.get(material.subject_id, ""), "posted": material.createdAt,
            "published": material.is_published, "visibility": material.visibility,
            "items": items_by_material.get(material.id, []),
        } for material in page]
        current_year = AcademicYear.objects.filter(
            og_code=request.user.og_code, isActive=True, status=True, is_current=True,
        ).values("id", "academic_year_name").first() if options else None
        return Response({**paginator.get_paginated_response(result), "options": options, "current_year": current_year})


class DownloadStudyMaterial(PortalView):
    def get(self, request, item_id):
        item = StudyMaterialItem.objects.filter(
            id=item_id, material_type="FILE", isActive=True,
            study_material_id__in=visible_materials(request.user).values("id"),
        ).first()
        if not item or not item.material_file or not item.material_file.storage.exists(item.material_file.name):
            return Response({"n": 0, "msg": "File unavailable."}, status=404)

        return FileResponse(
            item.material_file.open("rb"), as_attachment=True,
            filename=item.original_file_name or item.material_label, content_type="application/octet-stream",
        )


class MaterialPublication(PortalView):
    @transaction.atomic
    def post(self, request, material_id):
        user = request.user
        if isinstance(user, Candidate):
            return Response({"n": 0, "msg": "Faculty or administrator access required."}, status=403)
        published = serializers.BooleanField().run_validation(request.data.get("published"))
        materials = visible_materials(user).filter(pk=material_id)
        material = materials.select_for_update().first()
        if not material:
            return Response({"n": 0, "msg": "Study material not found."}, status=404)
        if material.is_published != published:
            materials.update(
                is_published=published, published_at=timezone.now() if published else None,
                updatedAt=timezone.now(), updatedBy=str(user.id),
            )
            if published:
                notify_material_published(material)
        return Response({"n": 1, "msg": "Study material published." if published else "Study material unpublished."})
