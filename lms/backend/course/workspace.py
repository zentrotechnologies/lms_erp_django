from django.db.models import Exists, OuterRef, Q
from django.http import FileResponse
from django.utils import timezone
from rest_framework import serializers
from rest_framework.response import Response

from adminauth.portal import PortalView, is_portal_admin
from candidate.models import Candidate
from helpers.validations import CustomPagination

from .models import StudyMaterial, StudyMaterialItem, StudentSubjectAllocation, Subject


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


class StudyMaterialLibrary(PortalView):
    def get(self, request):
        materials = visible_materials(request.user).order_by("-createdAt", "-id")
        search = request.query_params.get("search", "").strip()[:150]
        if search:
            subjects = Subject.objects.filter(og_code=request.user.og_code, subject_name__icontains=search)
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
        return Response(paginator.get_paginated_response(result))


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
    def post(self, request, material_id):
        user = request.user
        if isinstance(user, Candidate):
            return Response({"n": 0, "msg": "Faculty or administrator access required."}, status=403)
        published = serializers.BooleanField().run_validation(request.data.get("published"))
        materials = visible_materials(user).filter(pk=material_id)
        updated = materials.update(
            is_published=published, published_at=timezone.now() if published else None,
            updatedAt=timezone.now(), updatedBy=str(user.id),
        )
        if not updated:
            return Response({"n": 0, "msg": "Study material not found."}, status=404)
        return Response({"n": 1, "msg": "Study material published." if published else "Study material unpublished."})
