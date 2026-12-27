from django.db import models
from helpers.models import TrackingModel


class Ticket(TrackingModel):
    subject = models.CharField(max_length=255, null=True, blank=True)
    priority = models.CharField(max_length=30, null=True, blank=True, db_index=True)
    category = models.CharField(max_length=255, null=True, blank=True)
    requestername = models.CharField(max_length=255, null=True, blank=True)
    email = models.EmailField(null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    status = models.CharField(max_length=50, null=True, blank=True, db_index=True)
    raisedate = models.DateField(auto_now_add=True)
    raiseby = models.CharField(max_length=255, null=True, blank=True, db_index=True)
    ticketid = models.CharField(max_length=100, null=True, blank=True, unique=True)
    IPAddress = models.GenericIPAddressField(null=True, blank=True)
    isduplicate = models.BooleanField(default=False)
    parentticketid = models.CharField(max_length=255, null=True, blank=True)
    parent_college_id = models.CharField(max_length=255, null=True, blank=True)
    sub_college_id = models.CharField(max_length=255, null=True, blank=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)

    # College communication scope
    requester_type = models.CharField(max_length=30, null=True, blank=True, db_index=True)
    related_student_id = models.CharField(max_length=255, null=True, blank=True, db_index=True)
    department_id = models.BigIntegerField(null=True, blank=True, db_index=True)


class TicketAssign(TrackingModel):
    ticket = models.CharField(max_length=255, null=True, blank=True, db_index=True)
    username = models.CharField(max_length=255, null=True, blank=True)
    userid = models.CharField(max_length=255, null=True, blank=True, db_index=True)
    comment = models.TextField(null=True, blank=True)
    active = models.BooleanField(default=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)

class TicketAttachments(TrackingModel):
    ticket = models.CharField(max_length=255, null=True, blank=True, db_index=True)
    attachment = models.FileField(upload_to="attachment/", blank=True, null=True)
    comment = models.TextField(null=True, blank=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)

class TicketActivity(TrackingModel):
    ticket = models.CharField(max_length=255, null=True, blank=True, db_index=True)
    username = models.CharField(max_length=255, null=True, blank=True)
    userid = models.CharField(max_length=255, null=True, blank=True, db_index=True)
    comment = models.TextField(null=True, blank=True)
    attachment = models.FileField(upload_to="media/activity/attachment/", blank=True, null=True)
    isread = models.BooleanField(default=False)
    og_code = models.CharField(max_length=150, null=True, blank=True)

class FAQTicket(TrackingModel):
    ticket = models.CharField(max_length=255, null=True, blank=True, db_index=True)
    categoryId = models.CharField(max_length=255, null=True, blank=True)
    departmentId = models.CharField(max_length=255, null=True, blank=True)
    tags = models.CharField(max_length=255, null=True, blank=True)
    attachment = models.FileField(upload_to="media/activity/attachment/", blank=True, null=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)

# Keep confidential complaints out of the general support ticket and FAQ feeds.
class Complaint(models.Model):
    og_code = models.CharField(max_length=150, db_index=True)
    college_id = models.CharField(max_length=255, null=True)
    author_id = models.UUIDField()
    author_kind = models.CharField(max_length=12)
    author_name = models.CharField(max_length=255)
    category = models.CharField(max_length=40)
    subject = models.CharField(max_length=160)
    description = models.TextField()
    status = models.CharField(max_length=20, default="Open")
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    history = models.JSONField(default=list)
