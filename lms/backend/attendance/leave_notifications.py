from django.core.mail import EmailMessage
from django.db import transaction
from django.db.models import Q
from adminauth.hr import hr_designations
from adminauth.access_policy import has_department_menu
from adminauth.models import PortalNotification, UserAdmin
from adminauth.navigation import has_portal_menu


LEAVE_APPLICATION = "/my-links/leave-application"
LEAVE_MANAGEMENT = "/admin/leave-management"


def leave_notice(leave, recipients, destination, title, message):
    PortalNotification.objects.bulk_create([
        PortalNotification(
            og_code=leave.og_code, college_id=leave.college_id, recipient_id=recipient,
            recipient_kind="staff", destination=destination, title=title, message=message,
        )
        for recipient in set(recipients) if recipient
    ])


def notify_cover_assigned(leave, assignments):
    leave_notice(
        leave, (row["adjacent_faculty_id"] for row in assignments), "leave",
        "Lecture cover requested", "Open Leave Application to accept or decline your incoming lecture cover.",
    )


def notify_leave_reviewers(leave):
    staff = UserAdmin._base_manager.filter(og_code=leave.og_code, isActive=True, deactivate=False)
    reviewers = list(staff.filter(role=2))
    if leave.college_id:
        reviewers += list(staff.filter(role=3, college_id=leave.college_id))
    ids = {user.pk for user in reviewers if str(user.pk) != leave.applicant_id and has_portal_menu(user, LEAVE_MANAGEMENT)}
    if leave.hod_id:
        hod = staff.filter(pk=leave.hod_id, college_id=leave.college_id).first()
        if hod and str(hod.pk) != leave.applicant_id and has_department_menu(hod, LEAVE_MANAGEMENT):
            ids.add(hod.pk)
    leave_notice(leave, ids, "leave_review", "Leave ready for review",
                 f"Review the leave request for {leave.start_date:%d %b %Y} in Leave Management.")


def notify_leave_office(leave):
    staff = UserAdmin._base_manager.filter(og_code=leave.og_code, isActive=True, deactivate=False)
    hr = Q(role_code__iexact="HR") | Q(designation__in=hr_designations(leave.og_code).values("pk"))
    location = Q(college_id=leave.college_id) | Q(college_id__isnull=True)
    office = staff.filter(Q(role=2) | (hr & location)).exclude(pk=leave.applicant_id)
    applicant = staff.filter(pk=leave.applicant_id).first()
    name = " ".join(filter(None, [applicant.first_name, applicant.last_name])) if applicant else "Staff member"
    title = "Leave application received"
    message = f"{(name or applicant.email or 'Staff member')[:180]} requested leave from {leave.start_date:%d %b %Y} to {leave.end_date:%d %b %Y}."
    leave_notice(leave, [user.pk for user in office], "leave_review", title, message)
    addresses = {user.official_email or user.email for user in office} - {None, ""}
    if addresses:
        transaction.on_commit(lambda: EmailMessage(title, message, bcc=sorted(addresses)).send(), robust=True)
