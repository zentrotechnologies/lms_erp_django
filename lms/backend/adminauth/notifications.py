from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from adminauth.models import PortalNotification
from adminauth.portal import PortalView
from candidate.models import Candidate


class NotificationReadFields(serializers.Serializer):
    id = serializers.IntegerField(min_value=1, max_value=2**63 - 1, required=False)
    all = serializers.BooleanField(default=False)

    def validate(self, data):
        if ("id" in data) == data["all"]:
            raise serializers.ValidationError("Select a notification or mark all as read.")
        return data


class MyNotifications(PortalView):
    page_size = 20

    def inbox(self, user):
        return PortalNotification.objects.filter(
            og_code=user.og_code, recipient_id=user.pk,
            recipient_kind="student" if isinstance(user, Candidate) else "staff",
        )

    def get(self, request):
        inbox = self.inbox(request.user)
        unread = inbox.filter(read_at__isnull=True).count()
        if request.query_params.get("summary") == "1":
            return Response({"unread_count": unread})
        before = request.query_params.get("before")
        page = inbox
        if before is not None:
            cursor = serializers.IntegerField(min_value=1, max_value=2**63 - 1).run_validation(before)
            page = page.filter(pk__lt=cursor)
        rows = list(page.order_by("-id").values(
            "id", "college_id", "destination", "title", "message", "created_at", "read_at",
        )[:self.page_size + 1])
        more = len(rows) > self.page_size
        rows = rows[:self.page_size]
        return Response({
            "data": rows,
            "unread_count": unread,
            "next_before": rows[-1]["id"] if more else None,
        })

    def post(self, request):
        fields = NotificationReadFields(data=request.data)
        fields.is_valid(raise_exception=True)
        inbox = self.inbox(request.user)
        selection = inbox
        if not fields.validated_data["all"]:
            selection = inbox.filter(pk=fields.validated_data["id"])
            if not selection.exists():
                raise NotFound("Notification not found.")
        selection.filter(read_at__isnull=True).update(read_at=timezone.now())
        return Response({"unread_count": inbox.filter(read_at__isnull=True).count()})
