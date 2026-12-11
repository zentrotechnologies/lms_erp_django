from django.core.validators import URLValidator
from django.db.models import Q
from rest_framework import serializers
from rest_framework.exceptions import MethodNotAllowed, PermissionDenied
from rest_framework.generics import get_object_or_404
from rest_framework.response import Response

from adminauth.models import UserAdmin
from adminauth.portal import PortalView, is_portal_admin
from candidate.models import Candidate
from helpers.validations import CustomPagination

from .models import ElectronicResource


class ElectronicResourceSerializer(serializers.ModelSerializer):
    url = serializers.CharField(
        max_length=1000, allow_blank=True, required=False,
        validators=[URLValidator(schemes=("http", "https"))],
    )

    class Meta:
        model = ElectronicResource
        fields = ("id", "title", "category", "author", "publisher", "description", "url", "is_published")
        read_only_fields = ("id",)

    def validate(self, values):
        category = values.get("category", getattr(self.instance, "category", None))
        url = values.get("url", getattr(self.instance, "url", ""))
        if category != "BOOK" and not url:
            raise serializers.ValidationError({"url": "Enter an HTTP or HTTPS link for this resource."})
        return values


class ElectronicResourceCatalog(PortalView):
    def resources(self, request):
        user = request.user
        if not isinstance(user, Candidate) and not (isinstance(user, UserAdmin) and (user.role == 5 or is_portal_admin(user))):
            raise PermissionDenied()
        items = ElectronicResource.objects.filter(og_code=user.og_code, isActive=True)
        return items if is_portal_admin(user) else items.filter(is_published=True)

    def get(self, request, resource_id=None):
        items = self.resources(request)
        if resource_id is not None:
            return Response({"n": 1, "data": ElectronicResourceSerializer(get_object_or_404(items, pk=resource_id)).data})
        search = request.query_params.get("search", "").strip()[:150]
        if search:
            items = items.filter(Q(title__icontains=search) | Q(author__icontains=search) |
                                 Q(publisher__icontains=search) | Q(description__icontains=search))
        if category := request.query_params.get("category"):
            items = items.filter(category=serializers.ChoiceField(ElectronicResource.CATEGORIES).run_validation(category))
        paginator = CustomPagination()
        page = paginator.paginate_queryset(items.order_by("title", "id"), request, self)
        return Response(paginator.get_paginated_response(ElectronicResourceSerializer(page, many=True).data))

    def post(self, request, resource_id=None):
        if resource_id is not None:
            raise MethodNotAllowed(request.method)
        if not is_portal_admin(request.user):
            raise PermissionDenied()
        entry = ElectronicResourceSerializer(data=request.data)
        entry.is_valid(raise_exception=True)
        entry.save(og_code=request.user.og_code, createdBy=str(request.user.id))
        return Response({"n": 1, "msg": "Resource added.", "data": entry.data}, status=201)

    def patch(self, request, resource_id=None):
        if resource_id is None:
            raise MethodNotAllowed(request.method)
        if not is_portal_admin(request.user):
            raise PermissionDenied()
        entry = ElectronicResourceSerializer(get_object_or_404(self.resources(request), pk=resource_id), data=request.data, partial=True)
        entry.is_valid(raise_exception=True)
        entry.save(updatedBy=str(request.user.id))
        return Response({"n": 1, "msg": "Resource updated.", "data": entry.data})

    def delete(self, request, resource_id=None):
        if resource_id is None:
            raise MethodNotAllowed(request.method)
        if not is_portal_admin(request.user):
            raise PermissionDenied()
        entry = get_object_or_404(self.resources(request), pk=resource_id)
        entry.isActive = False
        entry.updatedBy = str(request.user.id)
        entry.save(update_fields=["isActive", "updatedBy"])
        return Response({"n": 1, "msg": "Resource removed."})
