from datetime import datetime, time
from uuid import UUID

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response

from adminauth.models import UserAdmin
from adminauth.navigation import has_portal_menu
from adminauth.portal import PortalView, is_teaching_staff, person_name
from attendance.models import CandidateAttendance, LeaveAdjacentLecture, LeaveApplication
from candidate.models import Candidate
from course.models import StudentSubjectAllocation, Subject
from helpers.college_scope import CollegeScope, current_college, use_scope
from master.models import College, OrganizationCollegeSettings

from .models import LectureEntry, PracticalBatch, TimetableSlot, TimetableTemplate, VisitingLecture


RESERVED = ("PENDING_HOME", "PENDING_FACULTY", "APPROVED", "CONDUCTED")
ACTIVE = ("APPROVED", "CONDUCTED")


def guest_visits(org, start, end):
    return VisitingLecture.objects.filter(
        og_code=org, lecture_date__range=(start, end), status__in=ACTIVE, isActive=True,
    )


def period_times(slot):
    try:
        def parse(value):
            try:
                return time.fromisoformat(value)
            except ValueError:
                return datetime.strptime(value, "%I:%M %p").time()

        start = parse(slot.start_time)
        end = parse(slot.end_time)
        if start >= end or start.tzinfo or end.tzinfo:
            raise ValueError
        return start, end
    except (ValueError, TypeError):
        raise ValidationError({"msg": "Enter a valid start and end time for the timetable slot."})


def current_templates(org, day):
    return TimetableTemplate._base_manager.filter(
        Q(effective_from__isnull=True) | Q(effective_from__lte=day),
        Q(effective_to__isnull=True) | Q(effective_to__gte=day),
        og_code=org, isActive=True,
    )


class GuestApplication(serializers.Serializer):
    host_college_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    faculty_id = serializers.UUIDField()
    slot_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    lecture_date = serializers.DateField()


class GuestDecision(serializers.Serializer):
    id = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    action = serializers.ChoiceField(("approve_home", "override_home", "accept", "decline", "cancel"))
    reason = serializers.CharField(required=False, max_length=1000, allow_blank=True)


class VisitingLectures(PortalView):
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not isinstance(request.user, UserAdmin) or request.user.role not in (2, 3, 5):
            raise PermissionDenied()
        if request.user.role != 2 and not current_college():
            raise PermissionDenied("A college assignment is required.")
        self.org = request.user.og_code
        if not OrganizationCollegeSettings.objects.filter(pk=self.org, enabled=True).exists():
            raise PermissionDenied("The multi-college workspace is not enabled for this organization.")
        if not has_portal_menu(request.user, "/lms/visiting-lectures"):
            raise PermissionDenied("The Guest Lecturers menu grant is required.")

    def managed_visits(self, user):
        rows = VisitingLecture.objects.filter(og_code=self.org, isActive=True)
        if user.role == 2:
            return rows
        if user.role == 3:
            return rows.filter(Q(home_college_id=current_college()) | Q(host_college_id=current_college()))
        return rows.filter(faculty_id=str(user.pk))

    def colleges(self):
        return College.objects.filter(og_code=self.org, isActive=True, status=True)

    def get(self, request):
        rows = list(self.managed_visits(request.user).order_by("-lecture_date", "-id"))
        college_labels = {str(pk): name for pk, name in self.colleges().values_list("pk", "college_name")}
        staff = {str(user.pk): user for user in UserAdmin._base_manager.filter(
            og_code=self.org, isActive=True, deactivate=False, role=5, college_id__in=college_labels,
        )}
        subjects = dict(Subject._base_manager.filter(og_code=self.org).values_list("id", "subject_name"))
        data = [{
            "id": row.id, "faculty": person_name(staff[row.faculty_id]) if row.faculty_id in staff else "Former faculty member",
            "home_college": college_labels.get(row.home_college_id), "host_college": college_labels.get(row.host_college_id),
            "subject": subjects.get(row.subject_id), "status": row.status, "date": row.lecture_date,
            "start_time": row.start_time, "end_time": row.end_time, "override_reason": row.override_reason,
            "actions": self.actions(request.user, row),
            "can_open_register": row.status in ACTIVE and (request.user.role != 3 or current_college() == row.host_college_id),
        } for row in rows]
        allowed_hosts = college_labels if request.user.role == 2 else {key: value for key, value in college_labels.items() if key == current_college()}
        return Response({"n": 1, "data": {
            "visits": data, "colleges": [{"id": key, "name": name} for key, name in allowed_hosts.items()] if request.user.role != 5 else [],
            "faculty": [{"id": user_id, "name": person_name(user), "home_college": user.college_id,
                         "home_name": college_labels[user.college_id]}
                        for user_id, user in staff.items() if is_teaching_staff(user)] if request.user.role != 5 else [],
        }})

    def host_college(self, request, college_id):
        if request.user.role == 5 or (request.user.role == 3 and str(college_id) != current_college()):
            raise PermissionDenied("Only the host college or Organization Admin can request a guest lecturer.")
        college = self.colleges().filter(pk=college_id).first()
        if college is None:
            raise NotFound("Host college not found.")
        return str(college.pk)

    def host_slots(self, college, day):
        templates = current_templates(self.org, day).filter(college_id=college)
        return TimetableSlot._base_manager.filter(
            og_code=self.org, isActive=True, college_id=college, day_of_week=day.weekday(),
            timetable_template_id__in=templates.values("id"),
        ).exclude(Q(subject_id__isnull=True) | Q(subject_id=""))

    @staticmethod
    def check_future(day):
        if day < timezone.localdate():
            raise ValidationError({"msg": "Select today or a future lecture date."})

    def slots(self, request):
        college_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1).run_validation(request.query_params.get("host_college_id"))
        day = serializers.DateField().run_validation(request.query_params.get("lecture_date"))
        self.check_future(day)
        college = self.host_college(request, college_id)
        used = VisitingLecture.objects.filter(
            og_code=self.org, host_college_id=college, lecture_date=day, status__in=RESERVED, isActive=True,
        )
        subjects = dict(Subject._base_manager.filter(og_code=self.org, isActive=True).values_list("id", "subject_name"))
        templates = {item.id: item.template_name for item in current_templates(self.org, day).filter(college_id=college)}
        data = []
        for slot in self.host_slots(college, day).exclude(pk__in=used.values("slot_id")).order_by("start_time", "id"):
            if not str(slot.subject_id).isdigit() or int(slot.subject_id) not in subjects:
                continue
            data.append({"id": slot.pk, "label": f"{slot.start_time}–{slot.end_time} · {subjects[int(slot.subject_id)]} · {templates[slot.timetable_template_id]}"})
        return Response({"n": 1, "data": data})

    def actions(self, user, row):
        status = row.status
        org_admin = user.role == 2
        home = user.role == 3 and current_college() == row.home_college_id
        host = user.role == 3 and current_college() == row.host_college_id
        lecturer = user.role == 5 and str(user.pk) == row.faculty_id
        actions = []
        if status == "PENDING_HOME":
            if home or org_admin:
                actions.extend(["override_home" if org_admin else "approve_home", "decline"])
        if status == "PENDING_FACULTY" and lecturer:
            actions.extend(["accept", "decline"])
        if status in ("PENDING_HOME", "PENDING_FACULTY", "APPROVED") and (host or org_admin):
            actions.append("cancel")
        return actions

    def check_conflicts(self, faculty, slot, day, start, end, exclude=None):
        if LeaveApplication._base_manager.filter(
            og_code=self.org, applicant_id=str(faculty.pk), isActive=True, status__iexact="APPROVED",
            start_date__lte=day, end_date__gte=day,
        ).exists():
            raise ValidationError({"msg": "The lecturer has approved leave on this date."})
        if LeaveAdjacentLecture._base_manager.filter(
            og_code=self.org, isActive=True, status="RESCHEDULED", slot_id=slot.id, lecture_date=day,
        ).exists() or LectureEntry._base_manager.filter(
            og_code=self.org, isActive=True, timetable_slot_id=slot.id, lecture_date=day,
        ).exists():
            raise ValidationError({"msg": "This slot already has a substitute or a lecture entry."})
        if guest_visits(self.org, day, day).filter(faculty_id=str(faculty.pk), start_time__lt=end, end_time__gt=start).exclude(pk=exclude).exists():
            raise ValidationError({"msg": "The lecturer has an overlapping guest lecture."})
        covers = LeaveAdjacentLecture._base_manager.filter(og_code=self.org, lecture_date=day, isActive=True, status="RESCHEDULED")
        lecturer_id = str(faculty.pk)
        scheduled = TimetableSlot._base_manager.filter(
            Q(faculty_id=lecturer_id) & ~Q(pk__in=covers.exclude(slot_id=None).values("slot_id")) |
            Q(pk__in=covers.filter(adjacent_faculty_id=lecturer_id).values("slot_id")),
            og_code=self.org, isActive=True, day_of_week=day.weekday(),
            timetable_template_id__in=current_templates(self.org, day).values("id"),
        )
        for lesson in scheduled:
            other_start, other_end = period_times(lesson)
            if start < other_end and end > other_start:
                raise ValidationError({"msg": "The lecturer has an overlapping timetable slot."})

    @transaction.atomic
    def post(self, request):
        if "action" in request.data:
            return self.decide(request)
        data = GuestApplication(data=request.data)
        data.is_valid(raise_exception=True)
        values = data.validated_data
        day = values["lecture_date"]
        self.check_future(day)
        host = self.host_college(request, values["host_college_id"])
        faculty = UserAdmin._base_manager.select_for_update().filter(
            pk=values["faculty_id"], og_code=self.org, role=5, isActive=True, deactivate=False,
        ).first()
        if not faculty or not is_teaching_staff(faculty) or not faculty.college_id or faculty.college_id == host or not any(
            str(key) == faculty.college_id for key in self.colleges().values_list("pk", flat=True)
        ):
            raise ValidationError({"msg": "Select teaching faculty from another college in this organization."})
        slot = self.host_slots(host, day).select_for_update().filter(pk=values["slot_id"]).first()
        if not slot or not str(slot.subject_id).isdigit():
            raise ValidationError({"msg": "Select a valid timetable slot in the host college."})
        if VisitingLecture.objects.filter(og_code=self.org, slot_id=slot.pk, lecture_date=day, isActive=True, status__in=RESERVED).exists():
            raise ValidationError({"msg": "This lecture slot already has a guest request."})
        start, end = period_times(slot)
        self.check_conflicts(faculty, slot, day, start, end)
        VisitingLecture.objects.create(
            og_code=self.org, host_college_id=host, home_college_id=faculty.college_id, faculty_id=str(faculty.pk),
            slot_id=slot.pk, lecture_date=day, subject_id=int(slot.subject_id), start_time=start, end_time=end,
            createdBy=str(request.user.pk),
        )
        return Response({"n": 1, "msg": "Guest lecture request submitted for home-college approval."}, status=201)

    def decide(self, request):
        data = GuestDecision(data=request.data)
        data.is_valid(raise_exception=True)
        values = data.validated_data
        row = self.managed_visits(request.user).select_for_update().filter(pk=values["id"]).first()
        if not row:
            raise NotFound("Guest lecture request not found.")
        action = values["action"]
        if action not in self.actions(request.user, row):
            raise PermissionDenied("This guest request is not awaiting your action.")
        now = timezone.now()
        if action in ("approve_home", "override_home"):
            if action == "override_home" and not values.get("reason"):
                raise ValidationError({"msg": "Enter the reason for overriding home-college approval."})
            self.check_future(row.lecture_date)
            row.home_reviewed_at = now
            row.home_reviewed_by = str(request.user.id)
            row.override_reason = values.get("reason", "") if action == "override_home" else ""
            row.status = "PENDING_FACULTY"
        elif action == "accept":
            self.check_future(row.lecture_date)
            faculty = UserAdmin._base_manager.select_for_update().get(pk=request.user.pk, og_code=self.org, isActive=True)
            if faculty.college_id != row.home_college_id or not is_teaching_staff(faculty):
                raise ValidationError({"msg": "The lecturer's home college or teaching eligibility changed."})
            slot = self.host_slots(row.host_college_id, row.lecture_date).select_for_update().filter(pk=row.slot_id).first()
            if not slot or str(slot.subject_id) != str(row.subject_id) or period_times(slot) != (row.start_time, row.end_time):
                raise ValidationError({"msg": "The host timetable changed. Ask the host college to submit a new request."})
            self.check_conflicts(faculty, slot, row.lecture_date, row.start_time, row.end_time, exclude=row.pk)
            row.faculty_reviewed_at = now
            row.status = "APPROVED"
        else:
            row.status = "CANCELLED" if action == "cancel" else "DECLINED"
        row.updatedAt = now
        row.updatedBy = str(request.user.pk)
        row.save()
        return Response({"n": 1, "msg": "Guest lecture request updated."})


class VisitingLectureSlots(VisitingLectures):
    http_method_names = ["get", "head", "options"]

    def get(self, request):
        return self.slots(request)

class GuestRegister(VisitingLectures):
    def find_visit(self, request, visit_id, lock=False):
        visits = self.managed_visits(request.user)
        if lock:
            visits = visits.select_for_update()
        row = visits.filter(pk=visit_id, status__in=ACTIVE).first()
        if row is None:
            raise NotFound("Approved guest lecture not found.")
        if request.user.role == 3 and current_college() != row.host_college_id:
            raise PermissionDenied("Only the host college and the assigned lecturer can open this register.")
        return row

    def lecture_details(self, visit, *, lock=False):
        slots = TimetableSlot._base_manager
        if lock:
            slots = slots.select_for_update()
        slot = slots.filter(pk=visit.slot_id, og_code=self.org, college_id=visit.host_college_id, isActive=True).first()
        template = current_templates(self.org, visit.lecture_date).filter(
            pk=slot.timetable_template_id, college_id=visit.host_college_id,
        ).first() if slot else None
        if not template or str(slot.subject_id) != str(visit.subject_id):
            raise ValidationError({"msg": "The host timetable changed."})
        scope = {"academic_year_id": template.academic_year_id, "course_id": template.course_id,
                 "class_id": template.class_group_id, "semester_id": template.semester_id}
        ids = StudentSubjectAllocation._base_manager.filter(
            **scope, college_id=visit.host_college_id, og_code=self.org, subject_id=visit.subject_id, isActive=True,
        ).exclude(student_id=None).values_list("student_id", flat=True)
        roster = set()
        for key in ids:
            try:
                roster.add(str(UUID(key)))
            except (TypeError, ValueError, AttributeError):
                continue
        if slot.batch_id and slot.lecture_type in ("PRACTICAL", "LAB"):
            batch = PracticalBatch._base_manager.filter(pk=slot.batch_id, college_id=visit.host_college_id,
                                                        og_code=self.org, isActive=True, **scope).first()
            if batch is None:
                raise ValidationError({"msg": "The host practical batch is unavailable."})
            roster.intersection_update(map(str, batch.student_ids))
        students = Candidate._base_manager.filter(
            pk__in=roster, og_code=self.org, college_id=visit.host_college_id, isActive=True,
        ).order_by("last_name", "first_name", "id")
        return slot, scope, list(students)

    def get(self, request, visit_id):
        visit = self.find_visit(request, visit_id)
        _, _, students = self.lecture_details(visit)
        marks = dict(CandidateAttendance._base_manager.filter(
            college_id=visit.host_college_id, og_code=self.org, isActive=True,
            timetable_slot_id=str(visit.slot_id), attendance_date=visit.lecture_date,
        ).values_list("candidate_id", "absent"))
        return Response({"n": 1, "data": {
            "status": visit.status, "date": visit.lecture_date,
            "students": [{"id": str(student.pk), "name": person_name(student), "roll": student.roll_number,
                          "absent": marks.get(str(student.pk))} for student in students],
        }})

    @transaction.atomic
    def post(self, request, visit_id):
        visit = self.find_visit(request, visit_id, lock=True)
        if visit.status != "APPROVED" or visit.lecture_date > timezone.localdate():
            raise ValidationError({"msg": "Record attendance once, on or after the guest lecture date."})
        slot, scope, students = self.lecture_details(visit, lock=True)
        entries = serializers.DictField(child=serializers.BooleanField()).run_validation(request.data.get("attendance"))
        if set(entries) != {str(student.pk) for student in students}:
            raise ValidationError({"msg": "Mark all students on the host roster, then try again."})
        method = serializers.CharField(max_length=150).run_validation(request.data.get("teaching_method"))
        remarks = serializers.CharField(max_length=2000, allow_blank=True).run_validation(request.data.get("remarks", ""))
        actor = str(request.user.pk)
        now = timezone.now()
        with use_scope(CollegeScope(self.org, visit.host_college_id, request.user.role)):
            if LectureEntry.objects.filter(timetable_slot_id=slot.id, lecture_date=visit.lecture_date, isActive=True).exists():
                raise ValidationError({"msg": "This lecture already has a register entry."})
            LectureEntry.objects.create(
                **scope, og_code=self.org, faculty_id=visit.faculty_id, timetable_slot_id=slot.id,
                lecture_date=visit.lecture_date, start_time=slot.start_time, end_time=slot.end_time,
                teaching_method=method, remarks=remarks, lecture_status="COMPLETED", created_by=actor, createdBy=actor,
            )
            CandidateAttendance.objects.bulk_create([
                CandidateAttendance(
                    **{key: str(value) for key, value in scope.items()}, candidate_id=student_id, og_code=self.org,
                    faculty_id=visit.faculty_id, timetable_slot_id=str(slot.id), subject_id=str(visit.subject_id),
                    attendance_date=visit.lecture_date, absent=absent, createdBy=actor, updatedBy=actor, updatedAt=now,
                ) for student_id, absent in entries.items()
            ])
        visit.status = "CONDUCTED"
        visit.updatedAt = now
        visit.updatedBy = actor
        visit.save(update_fields=("status", "updatedAt", "updatedBy"))
        return Response({"n": 1, "msg": "Guest lecture and attendance recorded in the host college."})
