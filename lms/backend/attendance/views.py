from adminauth.hr import is_org_hr
from django.core.exceptions import ValidationError as DjangoValidationError
from schedule.leave_cover import teacher_filter, teaches
from django.shortcuts import render
from rest_framework.response import Response
from rest_framework.generics import GenericAPIView
import json
from datetime import datetime, date, timedelta, time
from django.utils import timezone
from django.db import transaction
from django.db.models import Q
from adminauth.portal import PortalAuthentication, person_name

from .models import *
from .staff_workspace import Coordinates, location_values, staff_today
from .leave_rules import assigned_hod, leave_days, leave_balances, leave_years, validate_leave_balance
from uuid import UUID, uuid4
from decimal import Decimal, InvalidOperation
from django.db.models import Case, CharField, Exists, OuterRef, Value, When
from django.db.models.functions import Cast
from .leave_payments import UNPAID_LEAVE
from .policy import payment_plan, policy
from course.models import FacultyCourseAllocation
from .leave_notifications import notify_leave_office, leave_notice, notify_cover_assigned, notify_leave_reviewers
from master.models import *
from candidate.models import *
from candidate.serializers import *
from enrollments.models import *
from enrollments.serializers import *
from .serializers import *
from master.serializers import *
from lms.settings import *
from django.contrib.auth.hashers import make_password,check_password
from adminauth.jwt import *
from helpers.validations import *
from rest_framework import permissions
from adminauth.views import save_file,sanitize_filename
from adminauth.common import convertcreationdate
from adminauth.models import UserAdmin, UserAdminToken
from usermanagement.models import Designation
from candidate.jwt import CandidateJWTAuthentication
from schedule.models import TimetableTemplate, TimetableSlot, LectureEntry
from course.models import Subject
# Create your views here.


def _encrypted_header(request):
    if 'encrypted' in request.headers.keys():
        return request.headers.get('encrypted')
    return ""


def _final_response(request, response_):
    encrypted_header = _encrypted_header(request)
    if encrypted_header == "1":
        data_to_serialize = convert_decimals_to_float(response_)
        encdata = encrypt_data(json.dumps(data_to_serialize))
        return Response(encdata, status=200)
    return Response(response_, status=200)


def _error_response(request, msg, data=None, n=0):
    return _final_response(request, {"n": n, "msg": msg, "data": data if data is not None else {}})


def _parse_date(value, field_name):
    if value in (None, ""):
        return None, None
    try:
        return datetime.strptime(str(value), '%Y-%m-%d').date(), None
    except (TypeError, ValueError):
        return None, '%s must be a valid date in YYYY-MM-DD format.' % field_name


def _requesting_admin(request):
    return UserAdmin.objects.filter(id=request.user.id, isActive=True).first()


def _is_admin_user(user):
    admin_obj = UserAdmin.objects.filter(id=user.id, isActive=True).first()
    if admin_obj is None:
        return False
    if admin_obj.role == 5:
        return False
    if str(admin_obj.role_code or '').strip().lower() in ('superadmin', 'admin'):
        return True
    return admin_obj.role in (1, 2, 3, 4)


def _enrich_leave_item(item):
    applicant_id = item.get('applicant_id')
    if applicant_id not in (None, ""):
        applicant = UserAdmin.objects.filter(id=applicant_id).first()
        if applicant is not None:
            item['applicant_name'] = person_name(applicant)
        else:
            item['applicant_name'] = None
    else:
        item['applicant_name'] = None
    for key, name_key in (('hod_id', 'hod_name'), ('hr_id', 'hr_name'), ('admin_id', 'admin_name'), ('reviewed_by', 'reviewed_by_name')):
        ref = item.get(key)
        if ref not in (None, ""):
            ref_user = UserAdmin.objects.filter(id=ref).first()
            item[name_key] = (person_name(ref_user)) if ref_user else None
        else:
            item[name_key] = None
    if item.get('status') not in (None, ""):
        item['status'] = str(item['status']).upper()
    item['admin_status'] = item['hr_status'] if item['hr_status'] != 'NA' else 'PENDING'
    item['can_edit'] = item.get('status') == 'PENDING' and not item.get('reviewed_at') and item.get('hod_status') == 'PENDING' and item['admin_status'] == 'PENDING'
    item['adjacent_lectures'] = _adjacent_lectures_for(item.get('id'))
    item['coverage_ready'] = all(row['status'] not in ('PENDING', 'DECLINED') for row in item['adjacent_lectures'])
    return item


def _faculty_display(user_obj):
    if user_obj is None:
        return None
    return person_name(user_obj)


def _subject_name(subject_id):
    if subject_id in (None, ""):
        return None
    subj = Subject.objects.filter(id=subject_id, isActive=True).first()
    return subj.subject_name if subj is not None else None


def _lectures_for_range(org, faculty_id, start, end):
    if start is None or end is None or start > end:
        return []
    templates = TimetableTemplate.objects.filter(
        Q(effective_from__isnull=True) | Q(effective_from__lte=end),
        Q(effective_to__isnull=True) | Q(effective_to__gte=start), og_code=org, isActive=True,
    ).in_bulk()
    slots = TimetableSlot.objects.filter(
        timetable_template_id__in=templates, og_code=org, isActive=True,
    ).exclude(Q(subject_id__isnull=True) | Q(subject_id="") | Q(faculty_id=""))
    if faculty_id:
        slots = slots.filter(teacher_filter(str(faculty_id)))
    slots = list(slots.order_by("start_time", "period_number", "id"))
    holidays = set(AttendanceHoliday.objects.filter(
        Q(og_code=org) | Q(og_code__isnull=True), isActive=True, holiday_date__range=(start, end),
    ).values_list("holiday_date", flat=True))
    results = []
    day = start
    while day <= end:
        if day not in holidays:
            for slot in slots:
                template = templates[slot.timetable_template_id]
                if slot.day_of_week == day.weekday() and (
                    not template.effective_from or template.effective_from <= day
                ) and (not template.effective_to or template.effective_to >= day):
                    results.append((day, slot))
        day += timedelta(days=1)
    return results


def _affected_lecture_slots(org, faculty_id, start_date, end_date):
    recorded = set(LectureEntry.objects.filter(
        og_code=org, faculty_id=str(faculty_id), isActive=True, lecture_date__range=(start_date, end_date),
    ).values_list("lecture_date", "timetable_slot_id"))
    return [(day, slot) for day, slot in _lectures_for_range(org, faculty_id, start_date, end_date)
            if (day, slot.id) not in recorded]


def _times_conflict(first, second):
    def times(slot):
        return tuple(_parse_clock(value, "time", date(2000, 1, 1))[0]
                     for value in (slot.start_time, slot.end_time))

    start, end = times(first)
    other_start, other_end = times(second)
    return (start < other_end and other_start < end) if all((start, end, other_start, other_end)) else (
        first.period_number == second.period_number
    )


def _cover_subjects(slot, faculty=None):
    if slot is None:
        return {}
    template = TimetableTemplate.objects.filter(pk=slot.timetable_template_id, og_code=slot.og_code, isActive=True).first()
    if not template:
        return {}
    allocations = FacultyCourseAllocation.objects.filter(
        og_code=slot.og_code, academic_year_id=template.academic_year_id, course_id=template.course_id,
        class_id=template.class_group_id, semester_id=template.semester_id, isActive=True,
    )
    if faculty:
        allocations = allocations.filter(faculty_id=faculty)
    subjects = dict(Subject.objects.filter(og_code=slot.og_code, isActive=True,
                    pk__in=allocations.values("subject_id")).values_list("id", "subject_name"))
    result = {}
    for member, subject in allocations.values_list("faculty_id", "subject_id").distinct():
        if subject in subjects:
            result.setdefault(member, []).append({"id": subject, "name": subjects[subject]})
    return result


def _adjacent_candidates(org, faculty_id, day, slot, current_leave=None):
    from schedule.models import BatchTeacher
    overlapping = [other for _, other in _lectures_for_range(org, None, day, day) if _times_conflict(slot, other)]
    busy = {str(other.faculty_id) for other in overlapping}
    busy.update(BatchTeacher.objects.filter(slot_id__in=[other.pk for other in overlapping])
                .values_list("faculty_id", flat=True))
    busy.update(LeaveApplication.objects.filter(
        og_code=org, isActive=True, status__in=("PENDING", "APPROVED"),
        start_date__lte=day, end_date__gte=day,
    ).exclude(pk=current_leave).values_list("applicant_id", flat=True))
    covers = list(LeaveAdjacentLecture.objects.filter(
        og_code=org, lecture_date=day, status__in=("PENDING", "ACCEPTED", "RESCHEDULED"), isActive=True,
    ).exclude(leave_application_id=str(current_leave)).values_list("slot_id", "adjacent_faculty_id"))
    cover_slots = TimetableSlot.objects.filter(og_code=org, pk__in=[pk for pk, _ in covers]).in_bulk()
    busy.update(substitute for pk, substitute in covers if pk in cover_slots and _times_conflict(slot, cover_slots[pk]))
    staff = UserAdmin.objects.filter(og_code=org, pk__in=list(_cover_subjects(slot)), role=5, isActive=True, deactivate=False).exclude(pk=faculty_id)
    return [{"faculty_id": str(employee.id), "faculty_name": _faculty_display(employee)}
            for employee in staff.order_by("first_name", "last_name", "id") if str(employee.id) not in busy]


def _adjacent_lectures_for(leave_id):
    return [{
        "slot_id": row.slot_id, "lecture_date": row.lecture_date, "lecture_no": row.period_number,
        "subject_id": row.subject_id, "subject_name": _subject_name(row.subject_id),
        "primary_faculty_id": row.primary_faculty_id, "adjacent_faculty_id": row.adjacent_faculty_id,
        "adjacent_faculty_name": _faculty_display(UserAdmin.objects.filter(pk=row.adjacent_faculty_id, og_code=row.og_code).first()),
        "status": row.status,
    } for row in LeaveAdjacentLecture.objects.filter(leave_application_id=str(leave_id), isActive=True)
        .order_by("lecture_date", "period_number")]


def _validate_adjacent_assignments(org, faculty_id, start_date, end_date, raw_assignments, current_leave=None):
    affected = {(day, slot.id): slot for day, slot in _affected_lecture_slots(org, faculty_id, start_date, end_date)}
    parsed = []
    chosen = {}
    # The organization row serializes concurrent cover reservations.
    org_staff = UserAdmin.objects.filter(og_code=org, role__in=(1, 2, 3, 4), isActive=True).order_by("id")
    list(org_staff.select_for_update().values_list("pk", flat=True)[:1])
    for raw in raw_assignments:
        if not isinstance(raw, dict):
            return None, "Provide a substitute for every affected lecture."
        day, error = _parse_date(raw.get("date"), "lecture date")
        if error or day is None:
            return None, error or "Lecture date is required."
        slot_value = raw.get("slot_id")
        try:
            slot_id = int(slot_value)
            staff_id = str(UUID(str(raw.get("faculty_id") or raw.get("adjacent_faculty_id"))))
        except (TypeError, ValueError):
            return None, "Select a valid lecture and substitute."
        slot = affected.get((day, slot_id))
        if slot is None or (day, slot_id) in chosen:
            return None, "The substitute list contains a duplicate or a lecture outside the leave dates."
        if staff_id not in {person["faculty_id"] for person in _adjacent_candidates(org, faculty_id, day, slot, current_leave)}:
            return None, f"The selected substitute is unavailable on {day} for period {slot.period_number}."
        if any(old_day == day and old_staff == staff_id and _times_conflict(slot, affected[(old_day, old_slot)])
               for (old_day, old_slot), old_staff in chosen.items()):
            return None, f"The same substitute is assigned to overlapping lectures on {day}."
        chosen[day, slot_id] = staff_id
        parsed.append({
            "lecture_date": day, "period_number": slot.period_number, "slot_id": slot_id,
            "subject_id": int(slot.subject_id) if str(slot.subject_id).isdigit() else None,
            "primary_faculty_id": str(faculty_id), "adjacent_faculty_id": staff_id,
        })
    if set(chosen) != set(affected):
        return None, "Select a substitute for every affected lecture before submitting."
    return parsed, None


def _leave_locked(leave):
    return (leave.status != "PENDING" or leave.reviewed_at is not None
            or leave.hod_status in ("APPROVED", "REJECTED") or leave.hr_status in ("APPROVED", "REJECTED"))


def _coverage_ready(leave):
    return not LeaveAdjacentLecture.objects.filter(
        leave_application_id=str(leave.id), og_code=leave.og_code, isActive=True,
        status__in=("PENDING", "DECLINED"),
    ).exists()


def _hr_leave_access(actor):
    from adminauth.hr import is_hr
    from adminauth.navigation import has_portal_menu
    return is_hr(actor) and has_portal_menu(actor, "/admin/leave-management")


def _may_view_leave(actor, leave):
    from adminauth.access_policy import department_staff, has_department_menu

    if str(actor.id) == str(leave.applicant_id):
        return True
    if _hr_leave_access(actor) and actor.og_code == leave.og_code and (is_org_hr(actor) or actor.college_id == leave.college_id):
        return True
    if not _coverage_ready(leave):
        return False
    if _is_admin_user(actor):
        return True
    return (
        str(actor.id) == str(leave.hod_id)
        and has_department_menu(actor, "/admin/leave-management")
        and department_staff(actor).filter(pk=leave.applicant_id).exists()
    )


class ApplyLeave(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    @transaction.atomic
    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        applicant = _requesting_admin(request)
        if applicant is None:
            return _error_response(request, 'logged in user not found')

        applicant = UserAdmin.objects.select_for_update().get(pk=applicant.pk)
        error, payload = _build_leave_payload(request, request_data, applicant)
        if error:
            return error

        serializer = LeaveApplicationSerializer(data=payload['data'])
        if serializer.is_valid():
            from helpers.college_scope import current_scope
            leave_obj = serializer.save(**({} if current_scope() else {"college_id": applicant.college_id}))
            for assignment in payload['parsed_adjacent']:
                LeaveAdjacentLecture.objects.create(
                    leave_application_id=str(leave_obj.id),
                    createdBy=str(applicant.id),og_code=str(request.user.og_code),
                    **assignment)
            notify_leave_office(leave_obj)
            notify_cover_assigned(leave_obj, payload["parsed_adjacent"])
            if not payload["parsed_adjacent"]:
                notify_leave_reviewers(leave_obj)
            item = serializer.data.copy()
            _enrich_leave_item(item)
            return _final_response(request, {
                "n": 1,
                'msg': 'Leave applied successfully.',
                'data': item
            })
        return _error_response(request, 'Leave not applied.', serializer.errors)


class SaveLeave(ApplyLeave):
    pass


def _build_leave_allocations(employee, data, start, end, day_type, existing):
    total = leave_days(start, end, day_type)
    raw = data.get("leave_allocations")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (ValueError, TypeError):
            return None, "Enter valid leave allocations."
    if raw is None:
        raw = [{"leave_type": data.get("leave_type"), "days": str(total)}]
    if not isinstance(raw, list) or len(raw) != 1 or not isinstance(raw[0], dict):
        return None, "Select exactly one leave type."
    name = str(raw[0].get("leave_type") or "").strip()
    if policy(name):
        kind = name
    else:
        kind = LeaveType.objects.filter(leave_type_name__iexact=name, og_code=employee.og_code, isActive=True).first()
        if not kind:
            return None, "Select a valid leave type."
        name = kind.leave_type_name
    error = validate_leave_balance(employee, kind, start, end, day_type, existing.pk if existing else None)
    if error:
        return None, error
    return [dict(leave_type=name, days=str(total), start_date=start.isoformat(), end_date=end.isoformat())], None


def _build_leave_payload(request, request_data, applicant, existing=None):
    start_date, err = _parse_date(request_data.get('start_date') or request_data.get('from_date'), 'start_date')
    if err:
        return _error_response(request, err), None
    end_date, err = _parse_date(request_data.get('end_date') or request_data.get('to_date'), 'end_date')
    if err:
        return _error_response(request, err), None
    reason = request_data.get('reason')
    day_type = (request_data.get('day_type') or 'Full Day').strip()
    if day_type.lower() not in ('half day', 'full day'):
        return _error_response(request, 'day_type must be Half Day or Full Day.'), None
    day_type = 'Half Day' if day_type.lower() == 'half day' else 'Full Day'

    if start_date is None:
        return _error_response(request, 'start_date is required.'), None
    if end_date is None:
        return _error_response(request, 'end_date is required.'), None
    if (end_date - start_date).days > 365:
        return _error_response(request, "Select at most 366 days."), None
    if start_date > end_date:
        return _error_response(request, 'end_date must be on or after start_date.'), None
    if day_type == 'Half Day' and start_date != end_date:
        return _error_response(request, 'Half Day leave must have the same start_date and end_date.'), None
    number_of_days = leave_days(start_date, end_date, day_type)
    if number_of_days <= 0:
        return _error_response(request, 'number_of_days must be greater than zero.'), None
    if reason in (None, ""):
        return _error_response(request, 'reason is required.'), None

    pay_parts, balance_error = _build_leave_allocations(applicant, request_data, start_date, end_date, day_type, existing)
    if balance_error:
        return _error_response(request, balance_error), None

    application_date = existing.application_date if existing else staff_today()
    document_url = existing.document if existing else None
    hod = assigned_hod(applicant)
    hod_id = str(hod.id) if hod else None
    raw_assignments = request_data.get('adjacent_assignments')
    if raw_assignments in (None, ""):
        raw_assignments = request_data.get('adjacent')
    if isinstance(raw_assignments, str):
        try:
            raw_assignments = json.loads(raw_assignments)
        except Exception:
            return _error_response(request, 'adjacent_assignments must be a valid JSON array.'), None
    if raw_assignments in (None, ""):
        raw_assignments = []
    if not isinstance(raw_assignments, list):
        return _error_response(request, 'adjacent_assignments must be a list.'), None

    parsed_adjacent, adj_err = _validate_adjacent_assignments(applicant.og_code, str(applicant.id), start_date, end_date, raw_assignments, existing.id if existing else None)
    if adj_err:
        return _error_response(request, adj_err), None

    uploaded_file = request.FILES.get("document")
    if uploaded_file:
        try:
            uploaded_file.name = f"{uuid4().hex}_{sanitize_filename(uploaded_file.name)}"
            document_url = save_file(os.path.join(settings.MEDIA_ROOT, "leave_documents"), uploaded_file, request)
        except OSError:
            return _error_response(request, "Document could not be uploaded."), None

    data = {
        'applicant_type': 'admin' if _is_admin_user(applicant) else 'faculty',
        'applicant_id': str(applicant.id),
        'leave_type': pay_parts[0]['leave_type'],
        'leave_allocations': pay_parts,
        'start_date': start_date,
        'end_date': end_date,
        'number_of_days': number_of_days,
        'reason': reason,
        'day_type': day_type,
        'application_date': application_date,
        'document': document_url,
        'hod_id': hod_id,
        'hr_id': None,
        'admin_id': None,
        'status': 'PENDING',
        'approval_level': 'HOD',
        'hod_status': 'PENDING',
        'hr_status': 'PENDING',
        'og_code': applicant.og_code,
        'createdBy': str(applicant.id),
    }
    return None, {'data': data, 'parsed_adjacent': parsed_adjacent}


class LeaveList(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def get(self, request):
        return self._respond(request, request.GET)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        return self._respond(request, request_data)

    def _respond(self, request, request_data):
        applicant = _requesting_admin(request)
        if applicant is None:
            return _error_response(request, 'logged in user not found')

        is_admin = _is_admin_user(applicant)
        hr = _hr_leave_access(applicant)
        qs = LeaveApplication.objects.filter(isActive=True,og_code=str(request.user.og_code))

        if request_data.get("mine") in (True, "1", 1):
            qs = qs.filter(applicant_id=str(applicant.id))
        elif not is_admin and not (hr and is_org_hr(applicant)):
            from adminauth.access_policy import department_staff, has_department_menu

            visible = Q(applicant_id=str(applicant.id))
            if hr:
                visible |= Q(college_id=applicant.college_id)
            if has_department_menu(applicant, "/admin/leave-management"):
                staff_ids = [str(pk) for pk in department_staff(applicant).values_list("pk", flat=True)]
                visible |= Q(hod_id=str(applicant.id), applicant_id__in=staff_ids)
            qs = qs.filter(visible)
        else:
            applicant_id = request_data.get('applicant_id')
            if applicant_id not in (None, ""):
                qs = qs.filter(applicant_id=applicant_id)
            applicant_type = request_data.get('applicant_type')
            if applicant_type not in (None, ""):
                qs = qs.filter(applicant_type=applicant_type)

        covers = LeaveAdjacentLecture.objects.filter(
            leave_application_id=Cast(OuterRef("pk"), output_field=CharField()), og_code=applicant.og_code,
            isActive=True, status__in=("PENDING", "DECLINED"),
        )
        if not hr:
            qs = qs.annotate(coverage_waiting=Exists(covers)).filter(Q(applicant_id=str(applicant.id)) | Q(coverage_waiting=False))
        status = request_data.get('status')
        if status not in (None, ""):
            qs = qs.filter(status=str(status).upper())
        leave_type = request_data.get('leave_type')
        if leave_type not in (None, ""):
            qs = qs.filter(leave_type=leave_type)

        result = []
        qs = qs.order_by(Case(When(status="PENDING", then=Value(0)), default=Value(1)), "start_date", "id")
        try:
            page = max(1, int(request_data.get("page") or 1))
        except (ValueError, TypeError):
            return _error_response(request, "Enter a valid page number.")
        count = qs.count()
        records = list(qs[(page - 1) * 10:page * 10])
        from master.models import College
        names = {str(pk): name for pk, name in College.objects.filter(
            og_code=applicant.og_code, pk__in=[r.college_id for r in records if str(r.college_id).isdigit() and len(str(r.college_id)) <= 18],
        ).values_list("pk", "college_name")}
        for record, item in zip(records, LeaveApplicationSerializer(records, many=True).data):
            item["college_name"] = names.get(record.college_id)
            _enrich_leave_item(item)
            owner = item["applicant_id"] == str(applicant.id)
            item["can_edit"] = owner and item["can_edit"]
            item["review_stages"] = []
            if not owner and item["status"] == "PENDING":
                if item.get("hod_id") == str(applicant.id) and not hr and not is_admin and item["hod_status"] == "PENDING":
                    item["review_stages"].append("HOD")
                if is_admin:
                    item["review_stages"].append("ADMIN")
                    employee = UserAdmin.objects.filter(pk=record.applicant_id, og_code=record.og_code).first()
                    if employee and record.start_date and record.end_date:
                        item["max_paid"] = sum(Decimal(part["paid_days"]) for part in payment_plan(employee, record))
                    else:
                        item["review_stages"] = []
            result.append(item)
        return _final_response(request, {
            "n": 1,
            'msg': 'Leave list found successfully.',
            'count': count,
            'data': result
        })


class LeaveDetails(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        leave_id = positive_record_id(request_data.get('id'))
        if leave_id is None:
            return _error_response(request, 'id is required.')

        applicant = _requesting_admin(request)
        if applicant is None:
            return _error_response(request, 'logged in user not found')

        leave_obj = LeaveApplication.objects.filter(id=leave_id, isActive=True,og_code=str(request.user.og_code)).first()
        if leave_obj is None:
            return _error_response(request, 'Leave not found.')

        if not _may_view_leave(applicant, leave_obj):
            return _error_response(request, 'You are not allowed to view this leave.')

        item = LeaveApplicationSerializer(leave_obj).data
        _enrich_leave_item(item)
        return _final_response(request, {
            "n": 1,
            'msg': 'Leave details found successfully.',
            'data': item
        })


class UpdateLeave(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    @transaction.atomic
    def post(self, request):
        data, error = handle_request_body(request)
        if error:
            return error
        actor = _requesting_admin(request)
        leave = _editable_leave(request, actor, data.get("id"))
        if leave is None:
            return _error_response(request, "Leave is unavailable or has already been reviewed.")
        employee = UserAdmin.objects.select_for_update().get(pk=leave.applicant_id, og_code=leave.og_code)
        values = {field: data.get(field, getattr(leave, field)) for field in ("leave_type", "start_date", "end_date", "day_type", "reason")}
        values["adjacent_assignments"] = data.get("adjacent_assignments", [
            {"date": row.lecture_date, "slot_id": row.slot_id, "faculty_id": row.adjacent_faculty_id}
            for row in LeaveAdjacentLecture.objects.filter(leave_application_id=str(leave.id), og_code=leave.og_code, isActive=True)
        ])
        values["leave_allocations"] = data.get("leave_allocations")
        was_ready = _coverage_ready(leave)
        existing_covers = {
            (row.lecture_date, row.slot_id): row for row in LeaveAdjacentLecture.objects.filter(
                leave_application_id=str(leave.id), og_code=leave.og_code, isActive=True,
            )
        }
        error, payload = _build_leave_payload(request, values, employee, existing=leave)
        if error:
            return error
        payload["data"]["createdBy"] = leave.createdBy
        payload["data"]["updatedBy"] = str(actor.id)
        new_covers = []
        for row in payload["parsed_adjacent"]:
            prior = existing_covers.get((row["lecture_date"], row["slot_id"]))
            if prior and prior.status != "DECLINED" and prior.adjacent_faculty_id != row["adjacent_faculty_id"]:
                return _error_response(request, "Only a substitute who declined can be replaced.")
            if prior and prior.adjacent_faculty_id == row["adjacent_faculty_id"]:
                row["status"] = prior.status
                row["subject_id"] = prior.subject_id
            else:
                new_covers.append(row)
        serializer = LeaveApplicationSerializer(leave, data=payload["data"], partial=True)
        if not serializer.is_valid():
            return _error_response(request, "Leave not updated.", serializer.errors)
        serializer.save()
        LeaveAdjacentLecture.objects.filter(leave_application_id=str(leave.id), og_code=leave.og_code, isActive=True).update(isActive=False)
        LeaveAdjacentLecture.objects.bulk_create([
            LeaveAdjacentLecture(leave_application_id=str(leave.id), og_code=leave.og_code, createdBy=str(actor.id), **row)
            for row in payload["parsed_adjacent"]
        ])
        notify_cover_assigned(leave, new_covers)
        if not was_ready and _coverage_ready(leave):
            notify_leave_reviewers(leave)
        return _final_response(request, {"n": 1, "msg": "Leave updated successfully.", "data": _enrich_leave_item(serializer.data.copy())})


def _editable_leave(request, actor, value):
    leave_id = positive_record_id(value)
    if actor is None or leave_id is None:
        return None
    leave = LeaveApplication.objects.select_for_update().filter(pk=leave_id, og_code=request.user.og_code, isActive=True).first()
    if leave and _may_view_leave(actor, leave) and (str(actor.id) == leave.applicant_id or _is_admin_user(actor)) and not _leave_locked(leave):
        return leave
    return None


class DeleteLeave(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    @transaction.atomic
    def post(self, request):
        data, error = handle_request_body(request)
        if error:
            return error
        leave = _editable_leave(request, _requesting_admin(request), data.get("id"))
        if leave is None:
            return _error_response(request, "Leave is unavailable or has already been reviewed.")
        leave.isActive = False
        leave.updatedBy = str(request.user.id)
        leave.save(update_fields=["isActive", "updatedBy"])
        LeaveAdjacentLecture.objects.filter(leave_application_id=str(leave.id), og_code=leave.og_code).update(isActive=False)
        return _final_response(request, {"n": 1, "msg": "Leave deleted successfully.", "data": {}})


class ReviewLeave(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    @transaction.atomic
    def post(self, request):
        data, error = handle_request_body(request)
        if error:
            return error
        reviewer = _requesting_admin(request)
        level = str(data.get("level") or "").upper()
        level = "ADMIN" if level == "HR" else level
        decision = str(data.get("status") or "").upper()
        record_id = positive_record_id(data.get("id"))
        if record_id is None or level not in ("HOD", "ADMIN") or decision not in ("APPROVED", "REJECTED"):
            return _error_response(request, "Select a leave application, review stage, and decision.")
        leave = LeaveApplication.objects.select_for_update().filter(
            pk=record_id, og_code=request.user.og_code, isActive=True, status="PENDING",
        ).first()
        if reviewer is None or leave is None or str(reviewer.id) == leave.applicant_id:
            return _error_response(request, "This leave is unavailable for review.")
        admin = _is_admin_user(reviewer)
        employee = UserAdmin.objects.select_for_update().filter(pk=leave.applicant_id, og_code=leave.og_code).first()
        if employee is None:
            return _error_response(request, "Employee not found.")
        hod = assigned_hod(employee)
        if level == "HOD":
            from adminauth.access_policy import has_department_menu

            allowed = (
                str(reviewer.id) == str(hod.id) and has_department_menu(reviewer, "/admin/leave-management")
                if hod else admin
            )
            field = "hod_status"
        else:
            allowed = admin
            field = "hr_status"
        if not allowed or (level == "HOD" and leave.hod_status != "PENDING") or not _coverage_ready(leave):
            return _error_response(request, "This request is not ready for your review.")
        setattr(leave, field, decision)
        cover_rows = LeaveAdjacentLecture.objects.filter(leave_application_id=str(leave.id), og_code=leave.og_code, isActive=True)
        if decision == "REJECTED":
            leave.status = leave.approval_level = "REJECTED"
            cover_rows.update(status="REJECTED")
        else:
            _, cover_error = _validate_adjacent_assignments(leave.og_code, leave.applicant_id, leave.start_date, leave.end_date, [
                {"date": cover.lecture_date, "slot_id": cover.slot_id, "faculty_id": cover.adjacent_faculty_id}
                for cover in cover_rows
            ], leave.id)
            if cover_error:
                return _error_response(request, cover_error)
            for cover in cover_rows:
                slot = TimetableSlot.objects.filter(pk=cover.slot_id, og_code=leave.og_code, isActive=True).first()
                subjects = _cover_subjects(slot, cover.adjacent_faculty_id).get(cover.adjacent_faculty_id, [])
                if cover.subject_id not in {item["id"] for item in subjects}:
                    return _error_response(request, "The substitute no longer teaches the selected subject.")
            if level == "HOD":
                leave.approval_level = "ADMIN"
            else:
                maximum = sum(Decimal(part["paid_days"]) for part in payment_plan(employee, leave))
                try:
                    paid = Decimal(str(data.get("paid_days", maximum)))
                except (InvalidOperation, ValueError):
                    return _error_response(request, "Enter a valid paid day count.")
                if not paid.is_finite() or not 0 <= paid <= maximum or paid % Decimal("0.5"):
                    return _error_response(request, f"Choose 0 to {maximum} paid days in half-day steps.")
                leave.leave_allocations = payment_plan(employee, leave, paid)
                leave.status = leave.approval_level = "APPROVED"
                cover_rows.update(status="RESCHEDULED")
        if level == "HOD":
            leave.hod_id = str(reviewer.id)
        else:
            leave.admin_id = str(reviewer.id)
        leave.reviewed_by = leave.updatedBy = str(reviewer.id)
        leave.reviewed_at = timezone.now()
        leave.review_remarks = str(data.get("review_remarks") or "")
        leave.save()
        leave_notice(
            leave, [leave.applicant_id], "leave", "HOD approved leave" if leave.status == "PENDING" else f"Leave {leave.status.lower()}",
            "Your HOD approved this request. Final admin approval is pending." if leave.status == "PENDING" else
            f"Your leave request for {leave.start_date:%d %b %Y} was {leave.status.lower()}.",
        )
        message = {
            "REJECTED": "Leave rejected.", "APPROVED": "Leave approved.",
            "PENDING": f"{level} approval recorded. Waiting for {leave.approval_level} approval.",
        }[leave.status]
        return _final_response(request, {"n": 1, "msg": message, "data": _enrich_leave_item(LeaveApplicationSerializer(leave).data.copy())})


class LeaveCoverRequests(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def get(self, request):
        scope = {"og_code": request.user.og_code, "adjacent_faculty_id": str(request.user.id), "isActive": True}
        rows = list(LeaveAdjacentLecture.objects.filter(**scope, status__in=("PENDING", "ACCEPTED", "DECLINED", "RESCHEDULED"))
                    .order_by("lecture_date", "period_number", "id"))
        leaves = {str(leave.id): leave for leave in LeaveApplication.objects.filter(
            pk__in=[row.leave_application_id for row in rows if str(row.leave_application_id).isdigit()],
            og_code=request.user.og_code, isActive=True,
        )}
        slots = TimetableSlot.objects.filter(pk__in=[row.slot_id for row in rows], og_code=request.user.og_code).in_bulk()
        staff = {str(employee.id): employee for employee in UserAdmin.objects.filter(
            pk__in={row.primary_faculty_id for row in rows}, og_code=request.user.og_code,
        )}
        result = [{
            "id": row.id, "lecture_date": row.lecture_date, "lecture_no": row.period_number,
            "subject_name": _subject_name(row.subject_id), "status": row.status,
            "faculty_name": person_name(staff[row.primary_faculty_id]) if row.primary_faculty_id in staff else "",
            "start_time": slots[row.slot_id].start_time if row.slot_id in slots else None,
            "end_time": slots[row.slot_id].end_time if row.slot_id in slots else None,
            "subjects": _cover_subjects(slots.get(row.slot_id), row.adjacent_faculty_id).get(row.adjacent_faculty_id, []) if row.status == "PENDING" else [],
            "can_review": row.status == "PENDING" and leaves[row.leave_application_id].status == "PENDING",
        } for row in rows if row.leave_application_id in leaves]
        return _final_response(request, {"n": 1, "data": result, "msg": "Incoming lecture coverage requests loaded."})

    @transaction.atomic
    def post(self, request):
        data, error = handle_request_body(request)
        if error:
            return error
        decision = str(data.get("status") or "").upper()
        record_id = positive_record_id(data.get("id"))
        if record_id is None or decision not in ("ACCEPTED", "DECLINED"):
            return _error_response(request, "Choose a coverage request and a decision.")
        scope = {"og_code": request.user.og_code, "adjacent_faculty_id": str(request.user.id), "isActive": True}
        row = LeaveAdjacentLecture.objects.filter(pk=record_id, **scope).first()
        if row is None or not str(row.leave_application_id).isdigit():
            return _error_response(request, "Coverage request not found.")
        leave = LeaveApplication.objects.select_for_update().filter(
            pk=row.leave_application_id, og_code=request.user.og_code, isActive=True, status="PENDING",
        ).first()
        if decision == "ACCEPTED" and leave:
            slot = TimetableSlot.objects.filter(pk=row.slot_id, og_code=leave.og_code, isActive=True).first()
            options = _cover_subjects(slot, row.adjacent_faculty_id).get(row.adjacent_faculty_id, [])
            selected = options[0]["id"] if len(options) == 1 else positive_record_id(data.get("subject_id"))
            if selected not in {item["id"] for item in options}:
                return _error_response(request, "Select a subject you teach in this class and semester.")
            row.subject_id = selected
        if leave is None or not LeaveAdjacentLecture.objects.filter(pk=row.id, **scope, status="PENDING").update(
            subject_id=row.subject_id,
            status=decision, updatedBy=str(request.user.id), updatedAt=timezone.now(),
        ):
            return _error_response(request, "This coverage request is no longer pending.")
        leave_notice(
            leave, [leave.applicant_id], "leave", f"Lecture cover {decision.lower()}",
            "Open Leave Application to review the substitute response.",
        )
        if decision == "ACCEPTED" and _coverage_ready(leave):
            notify_leave_reviewers(leave)
        return _final_response(request, {"n": 1, "data": {}, "msg": "Lecture coverage accepted." if decision == "ACCEPTED" else "Lecture coverage declined."})


class LeaveTimetable(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        data, error = handle_request_body(request)
        if error:
            return error
        actor = _requesting_admin(request)
        if actor is None:
            return _error_response(request, "Employee not found.")
        start, start_error = _parse_date(data.get("start_date"), "Start date")
        end, end_error = _parse_date(data.get("end_date"), "End date")
        if start_error or end_error or start is None or end is None or end < start:
            return _error_response(request, start_error or end_error or "Enter a valid date range.")
        if (end - start).days > 365:
            return _error_response(request, "Select at most 366 days.")
        years = leave_years(actor.og_code)
        if not years.filter(start_date__lte=start, end_date__gte=start).exists() or not years.filter(start_date__lte=end, end_date__gte=end).exists():
            return _error_response(request, "Select dates within configured academic years.")
        leave = None
        if data.get("leave_id"):
            leave = LeaveApplication.objects.filter(pk=data["leave_id"], og_code=actor.og_code, isActive=True).first()
            if leave is None or leave.applicant_id != str(actor.id):
                return _error_response(request, "Leave not found.")
        current_leave = leave.id if leave else None
        rows = []
        for day, slot in _affected_lecture_slots(actor.og_code, actor.id, start, end):
            rows.append({
                "date": day, "slot_id": slot.id, "lecture_no": slot.period_number, "start_time": slot.start_time,
                "end_time": slot.end_time, "subject_name": _subject_name(slot.subject_id),
                "adjacent_candidates": _adjacent_candidates(actor.og_code, actor.id, day, slot, current_leave),
            })
        return _final_response(request, {"n": 1, "data": rows, "msg": "Leave timetable loaded."})


class FacultyTimetable(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        user = _requesting_admin(request)
        if user is None:
            return _error_response(request, 'logged in user not found')

        start_date, err = _parse_date(request_data.get('start_date') or request_data.get('from_date'), 'start_date')
        if err or start_date is None:
            return _error_response(request, 'start_date is required (YYYY-MM-DD).')
        end_date, err = _parse_date(request_data.get('end_date') or request_data.get('to_date') or request_data.get('start_date'), 'end_date')
        if err:
            return _error_response(request, err)
        if start_date > end_date:
            return _error_response(request, 'end_date must be on or after start_date.')
        if (end_date - start_date).days > 31:
            return _error_response(request, 'Date range is too large (maximum 31 days).')

        faculty_id = request_data.get('faculty_id') or str(user.id)
        if faculty_id in (None, ""):
            return _error_response(request, 'Could not determine the faculty.')
        faculty_user = UserAdmin.objects.filter(id=faculty_id, isActive=True,og_code=str(request.user.og_code)).first()
        if faculty_user is None:
            return _error_response(request, 'Faculty not found.')

        rows_map = {}
        for day, meeting in _lectures_for_range(str(user.og_code), faculty_id, start_date, end_date):
            slot = {'date': day, 'period_number': meeting.period_number, 'start_time': meeting.start_time,
                    'end_time': meeting.end_time, 'subject_id': meeting.subject_id}
            key = (slot['date'], slot['period_number'])
            rows_map[key] = {
                'date': slot['date'],
                'lecture_no': slot['period_number'],
                'start_time': slot['start_time'],
                'end_time': slot['end_time'],
                'subject_id': slot['subject_id'],
                'subject_name': _subject_name(slot['subject_id']),
                'faculty_id': str(faculty_id),
                'faculty_name': _faculty_display(faculty_user),
                'status': 'SCHEDULED',
                'assigned_faculty_id': str(faculty_id),
                'assigned_faculty_name': _faculty_display(faculty_user),
                'original_faculty_id': None,
                'original_faculty_name': None,
                'leave_id': None,
            }

        for row in LeaveAdjacentLecture.objects.filter(
                primary_faculty_id=str(faculty_id),
                lecture_date__gte=start_date, lecture_date__lte=end_date,
                status='RESCHEDULED', isActive=True,og_code=str(request.user.og_code)):
            key = (row.lecture_date, row.period_number)
            adjacent = UserAdmin.objects.filter(id=row.adjacent_faculty_id).first()
            existing = rows_map.get(key)
            if existing is not None:
                existing['subject_id'] = row.subject_id
                existing['subject_name'] = _subject_name(row.subject_id)
                existing['status'] = 'REASSIGNED'
                existing['assigned_faculty_id'] = str(row.adjacent_faculty_id)
                existing['assigned_faculty_name'] = _faculty_display(adjacent)
                existing['leave_id'] = row.leave_application_id
            else:
                rows_map[key] = {
                    'date': row.lecture_date,
                    'lecture_no': row.period_number,
                    'start_time': None,
                    'end_time': None,
                    'subject_id': row.subject_id,
                    'subject_name': _subject_name(row.subject_id),
                    'faculty_id': str(faculty_id),
                    'faculty_name': _faculty_display(faculty_user),
                    'status': 'REASSIGNED',
                    'assigned_faculty_id': str(row.adjacent_faculty_id),
                    'assigned_faculty_name': _faculty_display(adjacent),
                    'original_faculty_id': str(faculty_id),
                    'original_faculty_name': _faculty_display(faculty_user),
                    'leave_id': row.leave_application_id,
                }

        for entry in LectureEntry.objects.filter(
                faculty_id=str(faculty_id),
                lecture_date__gte=start_date, lecture_date__lte=end_date,
                lecture_status='RESCHEDULED', isActive=True,og_code=str(request.user.og_code)):
            key = (entry.lecture_date, entry.timetable_slot_id)
            leave_match = None
            if entry.remarks:
                leave_match = entry.remarks.split(' ')[-2] if str(entry.remarks).startswith('Substitute for leave #') else None
            period = None
            slot_obj = TimetableSlot.objects.filter(id=entry.timetable_slot_id,og_code=str(request.user.og_code)).first() if entry.timetable_slot_id else None
            if slot_obj is not None:
                period = slot_obj.period_number
            row_key = (entry.lecture_date, period) if period is not None else None
            if row_key is None:
                continue
            existing = rows_map.get(row_key)
            if existing is not None:
                existing['status'] = 'RESCHEDULED'
                existing['faculty_id'] = str(faculty_id)
                existing['faculty_name'] = _faculty_display(faculty_user)
                existing['assigned_faculty_id'] = str(faculty_id)
                existing['assigned_faculty_name'] = _faculty_display(faculty_user)
                existing['subject_id'] = entry.course_id
                existing['subject_name'] = _subject_name(entry.course_id)
                existing['start_time'] = entry.start_time
                existing['end_time'] = entry.end_time
                existing['original_faculty_id'] = None
                existing['original_faculty_name'] = None
                existing['leave_id'] = entry.leave_id if hasattr(entry, 'leave_id') else leave_match
            else:
                rows_map[row_key] = {
                    'date': entry.lecture_date,
                    'lecture_no': period,
                    'start_time': entry.start_time,
                    'end_time': entry.end_time,
                    'subject_id': entry.course_id,
                    'subject_name': _subject_name(entry.course_id),
                    'faculty_id': str(faculty_id),
                    'faculty_name': _faculty_display(faculty_user),
                    'status': 'RESCHEDULED',
                    'assigned_faculty_id': str(faculty_id),
                    'assigned_faculty_name': _faculty_display(faculty_user),
                    'original_faculty_id': None,
                    'original_faculty_name': None,
                    'leave_id': leave_match,
                }

        result = []
        sr_no = 1
        for key in sorted(rows_map.keys()):
            item = rows_map[key]
            item['sr_no'] = sr_no
            sr_no += 1
            result.append(item)
        return _final_response(request, {
            "n": 1,
            'msg': 'Faculty timetable found successfully.',
            'data': result
        })


WORK_START = time(9, 30)
WORK_END = time(18, 30)
LATE_THRESHOLD = time(10, 30)
EARLY_THRESHOLD = time(17, 30)


def _designation_name(designation_id):
    if designation_id in (None, ""):
        return ""
    desig = Designation.objects.filter(id=designation_id).first()
    return desig.role_name if desig is not None else ""


def _faculty_profile(faculty_id):
    u = UserAdmin.objects.filter(id=faculty_id, isActive=True).first()
    if u is None:
        return None
    return {
        'faculty_id': str(u.id),
        'name': _faculty_display(u),
        'email': u.email or '',
        'employee_code': u.employee_code or '',
        'designation_id': u.designation,
        'designation': _designation_name(u.designation),
    }


def _approved_leave_on(faculty_id, d):
    return LeaveApplication.objects.filter(
        applicant_id=str(faculty_id), isActive=True, status='APPROVED',
        start_date__lte=d, end_date__gte=d).exists()


def _is_holiday(d, org):
    return AttendanceHoliday.objects.filter(
        Q(og_code=org) | Q(og_code__isnull=True), holiday_date=d, isActive=True,
    ).exists()


def _parse_clock(value, field_name, base_date):
    if value in (None, ""):
        return None, None
    raw = str(value).strip()
    try:
        parsed = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            parsed = timezone.make_aware(parsed)
        return parsed, None
    except ValueError:
        pass
    try:
        parsed_time = datetime.strptime(raw, '%H:%M').time()
    except ValueError:
        return None, '%s must be HH:MM or ISO datetime.' % field_name
    combined = datetime.combine(base_date, parsed_time)
    if timezone.is_naive(combined):
        combined = timezone.make_aware(combined)
    return combined, None


def _may_access_staff_attendance(actor, faculty_id, *, write=False):
    from adminauth.access_policy import department_staff, has_department_menu
    from helpers.college_scope import current_scope

    if not current_scope() or _is_admin_user(actor) or str(actor.id) == str(faculty_id):
        return True
    if not write and has_department_menu(actor, "/lms/reports"):
        try:
            return department_staff(actor).filter(pk=faculty_id).exists()
        except (ValueError, DjangoValidationError):
            return False
    return False


def _facility_day_status(faculty_id, d, org):
    base = {
        'date': d,
        'day_name': d.strftime('%A'),
        'week_day': d.weekday(),
        'check_in': None,
        'check_out': None,
        'total_hours': None,
        'is_late': False,
        'is_early': False,
        'remarks': '',
    }
    if _approved_leave_on(faculty_id, d):
        base['status'] = 'LEAVE'
        base['remarks'] = 'Approved leave'
        return base
    fa = FacultyAttendance.objects.filter(faculty_id=str(faculty_id), attendance_date=d, isActive=True).first()
    if fa is not None and (fa.check_in is not None or fa.check_out is not None):
        late = fa.check_in is not None and fa.check_in.time() > LATE_THRESHOLD
        early = fa.check_out is not None and fa.check_out.time() < EARLY_THRESHOLD
        if late and early:
            status = 'LATE_EARLY'
        elif late:
            status = 'LATE'
        elif early:
            status = 'EARLY'
        else:
            status = 'PRESENT'
        base.update({
            'status': status,
            'check_in': fa.check_in,
            'check_out': fa.check_out,
            'total_hours': float(fa.total_hours) if fa.total_hours is not None else None,
            'is_late': late,
            'is_early': early,
            'remarks': fa.remarks or '',
        })
        return base
    if d.weekday() >= 5:
        base['status'] = 'WEEKLY_OFF'
        base['remarks'] = 'Weekly off'
        return base
    if _is_holiday(d, org):
        base['status'] = 'HOLIDAY'
        base['remarks'] = 'Holiday'
        return base
    base['status'] = 'ABSENT'
    base['remarks'] = 'No attendance entry'
    return base


class MarkFacultyAttendance(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    @transaction.atomic
    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        user = _requesting_admin(request)
        if user is None:
            return _error_response(request, 'logged in user not found')

        if not _is_admin_user(user):
            return _error_response(request, 'Use Staff Attendance to record a location-verified check-in or check-out.')

        faculty_id = request_data.get('faculty_id') or str(user.id)
        if not _may_access_staff_attendance(user, faculty_id, write=True):
            return Response({'n': 0, 'msg': 'Attendance is outside your workspace.'}, status=403)
        if faculty_id in (None, ""):
            return _error_response(request, 'Could not determine the faculty.')
        if str(faculty_id) != str(user.id) and not _is_admin_user(user):
            return _error_response(request, 'You are only allowed to mark your own attendance.')

        faculty_user = UserAdmin.objects.select_for_update().filter(id=faculty_id, isActive=True,og_code=str(request.user.og_code)).first()
        if faculty_user is None:
            return _error_response(request, 'Faculty not found.')

        attendance_date, err = _parse_date(request_data.get('attendance_date') or request_data.get('date'), 'attendance_date')
        if err:
            return _error_response(request, err)
        if attendance_date is None:
            attendance_date = timezone.localdate()

        today = timezone.localdate()
        if attendance_date > today:
            return _error_response(request, 'Attendance cannot be marked for a future date.')

        if _approved_leave_on(faculty_id, attendance_date):
            return _error_response(request, 'Faculty is on approved leave on this date (check-in/check-out not applicable).')
        if attendance_date.weekday() >= 5:
            return _error_response(request, 'Cannot mark attendance on a weekly off day.')
        if _is_holiday(attendance_date, str(request.user.og_code)):
            return _error_response(request, 'Cannot mark attendance on a holiday.')

        check_in, err = _parse_clock(request_data.get('check_in'), 'check_in', attendance_date)
        if err:
            return _error_response(request, err)
        check_out, err = _parse_clock(request_data.get('check_out'), 'check_out', attendance_date)
        if err:
            return _error_response(request, err)
        if check_in is None and check_out is None:
            return _error_response(request, 'Provide check_in and/or check_out.')
        if check_out is not None and check_in is None:
            return _error_response(request, 'check_in is required when providing check_out.')
        if check_in is not None and check_out is not None:
            if check_out < check_in:
                return _error_response(request, 'Check-out cannot be before check-in.')

        locations = {}
        for field, stamp in (("check_in", check_in), ("check_out", check_out)):
            if stamp is not None:
                location = Coordinates(data=request_data.get(field + "_location"))
                if not location.is_valid():
                    return _error_response(request, f"A valid location is required for {field.replace('_', ' ')}.")
                locations[field + "_location"] = location_values(location.validated_data)

        fa, _ = FacultyAttendance.objects.get_or_create(
            faculty_id=str(faculty_id),
            attendance_date=attendance_date,
            defaults={'createdBy': str(user.id), 'isActive': True, 'og_code': str(request.user.og_code)})
        for field, location in locations.items():
            setattr(fa, field, location)
        fa.og_code = str(request.user.og_code)
        fa.updatedBy = str(user.id)
        fa.updatedAt = timezone.now()
        if check_in is not None:
            fa.check_in = check_in
        if check_out is not None:
            fa.check_out = check_out

        late = fa.check_in is not None and fa.check_in.time() > LATE_THRESHOLD
        early = fa.check_out is not None and fa.check_out.time() < EARLY_THRESHOLD
        if fa.check_in is not None and fa.check_out is not None:
            fa.total_hours = round((fa.check_out - fa.check_in).total_seconds() / 3600.0, 2)
        fa.is_late = late
        fa.is_early = early
        if late and early:
            fa.day_status = 'LATE_EARLY'
        elif late:
            fa.day_status = 'LATE'
        elif early:
            fa.day_status = 'EARLY'
        elif fa.check_in is not None or fa.check_out is not None:
            fa.day_status = 'PRESENT'
        fa.save()

        item = {
            'faculty': _faculty_profile(faculty_id),
            'attendance_date': fa.attendance_date,
            'day_name': fa.attendance_date.strftime('%A'),
            'check_in': fa.check_in,
            'check_out': fa.check_out,
            'total_hours': float(fa.total_hours) if fa.total_hours is not None else None,
            'day_status': fa.day_status,
            'is_late': fa.is_late,
            'is_early': fa.is_early,
            'remarks': fa.remarks or '',
        }
        return _final_response(request, {
            "n": 1,
            'msg': 'Attendance marked successfully.',
            'data': item
        })


class FacultyDailyAttendance(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        user = _requesting_admin(request)
        if user is None:
            return _error_response(request, 'logged in user not found')

        faculty_id = request_data.get('faculty_id') or str(user.id)
        if not _may_access_staff_attendance(user, faculty_id):
            return Response({'n': 0, 'msg': 'Attendance is outside your workspace.'}, status=403)
        if faculty_id in (None, ""):
            return _error_response(request, 'Could not determine the faculty.')

        start_date, err = _parse_date(request_data.get('start_date') or request_data.get('from_date'), 'start_date')
        if err or start_date is None:
            return _error_response(request, 'start_date is required (YYYY-MM-DD).')
        end_date, err = _parse_date(request_data.get('end_date') or request_data.get('to_date') or request_data.get('start_date'), 'end_date')
        if err:
            return _error_response(request, err)
        if start_date > end_date:
            return _error_response(request, 'end_date must be on or after start_date.')
        if (end_date - start_date).days + 1 > 90:
            return _error_response(request, 'Date range is too large (maximum 90 days).')

        faculty_user = UserAdmin.objects.filter(id=faculty_id, isActive=True).first()
        if faculty_user is None:
            return _error_response(request, 'Faculty not found.')

        rows = []
        d = start_date
        while d <= end_date:
            rows.append(_facility_day_status(faculty_id, d, str(request.user.og_code)))
            d += timedelta(days=1)
        return _final_response(request, {
            "n": 1,
            'msg': 'Faculty attendance found successfully.',
            'data': {
                'faculty': _faculty_profile(faculty_id),
                'rows': rows,
            }
        })


class FacultyAttendanceSummary(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        user = _requesting_admin(request)
        if user is None:
            return _error_response(request, 'logged in user not found')

        faculty_id = request_data.get('faculty_id') or str(user.id)
        if not _may_access_staff_attendance(user, faculty_id):
            return Response({'n': 0, 'msg': 'Attendance is outside your workspace.'}, status=403)
        if faculty_id in (None, ""):
            return _error_response(request, 'Could not determine the faculty.')

        start_date, err = _parse_date(request_data.get('start_date'), 'start_date')
        if err:
            return _error_response(request, err)
        end_date, err = _parse_date(request_data.get('end_date'), 'end_date')
        if err:
            return _error_response(request, err)
        month = request_data.get('month') or request_data.get('month_year')
        if start_date is None and month in (None, ""):
            today = timezone.localdate()
            start_date = today.replace(day=1)
            end_date = today
        elif start_date is not None and end_date is None:
            end_date = start_date
        elif start_date is None and month not in (None, ""):
            try:
                m = datetime.strptime(str(month), '%Y-%m').date()
                start_date = m.replace(day=1)
                next_month = (m.replace(day=28) + timedelta(days=4)).replace(day=1)
                end_date = next_month - timedelta(days=1)
            except ValueError:
                return _error_response(request, 'month must be YYYY-MM.')
        if end_date is None:
            end_date = start_date
        if start_date > end_date:
            return _error_response(request, 'end_date must be on or after start_date.')
        if (end_date - start_date).days + 1 > 90:
            return _error_response(request, 'Date range is too large (maximum 90 days).')

        faculty_user = UserAdmin.objects.filter(id=faculty_id, isActive=True,og_code=str(request.user.og_code)).first()
        if faculty_user is None:
            return _error_response(request, 'Faculty not found.')

        summary_counts = {}
        total_attended_hours_seconds = 0
        attended_days = 0
        d = start_date
        while d <= end_date:
            status = _facility_day_status(faculty_id, d, str(request.user.og_code))['status']
            summary_counts[status] = summary_counts.get(status, 0) + 1
            fa = FacultyAttendance.objects.filter(faculty_id=str(faculty_id), attendance_date=d, isActive=True,og_code=str(request.user.og_code)).first()
            if fa is not None and fa.total_hours is not None and status in ('PRESENT', 'LATE', 'EARLY', 'LATE_EARLY'):
                total_attended_hours_seconds += float(fa.total_hours)
                attended_days += 1
            d += timedelta(days=1)

        late_marks = summary_counts.get('LATE', 0) + summary_counts.get('LATE_EARLY', 0)
        early_marks = summary_counts.get('EARLY', 0) + summary_counts.get('LATE_EARLY', 0)

        eat = late_marks
        deduction_days = 0.0
        while eat >= 6:
            deduction_days += 1.0
            eat -= 6
        while eat >= 3:
            deduction_days += 0.5
            eat -= 3

        avg_daily_hours = round(total_attended_hours_seconds / attended_days, 2) if attended_days else 0

        return _final_response(request, {
            "n": 1,
            'msg': 'Faculty attendance summary found successfully.',
            'data': {
                'faculty': _faculty_profile(faculty_id),
                'start_date': start_date,
                'end_date': end_date,
                'total_days': (end_date - start_date).days + 1,
                'present_days': summary_counts.get('PRESENT', 0),
                'late_days': summary_counts.get('LATE', 0),
                'early_days': summary_counts.get('EARLY', 0),
                'late_early_days': summary_counts.get('LATE_EARLY', 0),
                'leave_days': summary_counts.get('LEAVE', 0),
                'weekly_off_days': summary_counts.get('WEEKLY_OFF', 0),
                'holiday_days': summary_counts.get('HOLIDAY', 0),
                'absent_days': summary_counts.get('ABSENT', 0),
                'late_marks': late_marks,
                'early_marks': early_marks,
                'avg_daily_hours': avg_daily_hours,
                'late_deduction_days': deduction_days,
            }
        })


class AddHoliday(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        user = _requesting_admin(request)
        if user is None:
            return _error_response(request, 'logged in user not found')
        if not _is_admin_user(user):
            return _error_response(request, 'Admin access required.')
        holiday_date, err = _parse_date(request_data.get('holiday_date'), 'holiday_date')
        if err or holiday_date is None:
            return _error_response(request, 'holiday_date is required (YYYY-MM-DD).')
        name = str(request_data.get('name') or '').strip()
        if not name or len(name) > 150:
            return _error_response(request, 'Enter a holiday name of up to 150 characters.')
        if not user.og_code:
            return _error_response(request, 'A college is required to manage holidays.')
        obj, _ = AttendanceHoliday.objects.update_or_create(
            holiday_date=holiday_date, og_code=user.og_code,
            defaults={'name': name, 'updatedBy': str(user.id), 'updatedAt': timezone.now(), 'isActive': True},
            create_defaults={'name': name, 'createdBy': str(user.id), 'isActive': True},
        )
        return _final_response(request, {
            "n": 1,
            'msg': 'Holiday saved successfully.',
            'data': {
                'id': obj.id,
                'holiday_date': obj.holiday_date,
                'name': obj.name,
            }
        })


class HolidayList(GenericAPIView):
    authentication_classes=[PortalAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        org = request.user.og_code
        holidays = AttendanceHoliday.objects.filter(Q(og_code=org) | Q(og_code__isnull=True), isActive=True)
        by_date = {}
        for holiday in holidays.order_by('holiday_date', 'id'):
            if holiday.holiday_date not in by_date or holiday.og_code == org:
                by_date[holiday.holiday_date] = holiday
        data = [{'id': h.id, 'holiday_date': h.holiday_date, 'name': h.name, 'shared': h.og_code is None}
                for h in by_date.values()]
        return _final_response(request, {
            "n": 1,
            'msg': 'Holidays found successfully.',
            'data': data
        })


class DeleteHoliday(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        user = _requesting_admin(request)
        if user is None:
            return _error_response(request, 'logged in user not found')
        if not _is_admin_user(user):
            return _error_response(request, 'Admin access required.')
        holiday_obj = AttendanceHoliday.objects.filter(id=request_data.get('id'), isActive=True,og_code=str(request.user.og_code)).first()
        if holiday_obj is None:
            return _error_response(request, 'Holiday not found.')
        holiday_obj.isActive = False
        holiday_obj.updatedBy = str(user.id)
        holiday_obj.updatedAt = timezone.now()
        holiday_obj.save()
        return _final_response(request, {
            "n": 1,
            'msg': 'Holiday deleted successfully.',
            'data': {'id': holiday_obj.id, 'holiday_date': holiday_obj.holiday_date, 'name': holiday_obj.name}
        })


import json

from django.utils import timezone
from rest_framework import permissions, serializers
from rest_framework.generics import GenericAPIView
from rest_framework.response import Response


class CandidateAttendanceMarkInputSerializer(serializers.Serializer):
    timetable_slot_id = serializers.IntegerField(min_value=1)
    candidate_ids = serializers.ListField(
        child=serializers.CharField(max_length=255), allow_empty=False,
    )
    attendance_date = serializers.DateField(
        input_formats=["%Y-%m-%d"]
    )
    attendance_status = serializers.ChoiceField(
        choices=["PRESENT", "ABSENT"]
    )
    remarks = serializers.CharField(
        max_length=255,
        required=False,
        allow_blank=True,
        allow_null=True,
    )


class MarkCandidateAttendance(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def _respond(self, request, n, msg, data=None):
        response_data = {
            "n": n,
            "msg": msg,
            "data": [] if data is None else data,
        }

        if request.headers.get("encrypted") == "1":
            response_data = convert_decimals_to_float(response_data)
            return Response(
                encrypt_data(json.dumps(response_data)),
                status=200,
            )

        return Response(response_data, status=200)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        attendance_status = request_data.get("attendance_status")

        # Support the existing "absent" request parameter.
        if attendance_status in (None, ""):
            raw_absent = request_data.get("absent")

            if isinstance(raw_absent, bool):
                attendance_status = (
                    "ABSENT" if raw_absent else "PRESENT"
                )
            elif isinstance(raw_absent, str):
                normalized = raw_absent.strip().lower()

                if normalized in ("absent", "true", "1"):
                    attendance_status = "ABSENT"
                elif normalized in ("present", "false", "0"):
                    attendance_status = "PRESENT"

        if isinstance(attendance_status, str):
            attendance_status = attendance_status.strip().upper()

        input_serializer = CandidateAttendanceMarkInputSerializer(
            data={
                "timetable_slot_id": request_data.get(
                    "timetable_slot_id"
                ),
                "candidate_ids": (
                    request_data["candidate_ids"] if "candidate_ids" in request_data
                    else [request_data.get("candidate_id") or request_data.get("student_id")]
                ),
                "attendance_date": request_data.get(
                    "attendance_date"
                ),
                "attendance_status": attendance_status,
                "remarks": request_data.get("remarks"),
            }
        )

        if not input_serializer.is_valid():
            return self._respond(
                request,
                0,
                "Validation failed.",
                input_serializer.errors,
            )

        values = input_serializer.validated_data
        faculty_id = str(request.user.id)
        og_code = str(request.user.og_code)
        attendance_date = values["attendance_date"]
        candidate_ids = list(dict.fromkeys(values["candidate_ids"]))
        bulk = "candidate_ids" in request_data

        try:
            with transaction.atomic():
                slot = TimetableSlot.objects.filter(
                    id=values["timetable_slot_id"],
                    isActive=True,
                    og_code=og_code,
                ).first()

                if slot is None:
                    raise ValueError("Timetable slot not found.")

                if not teaches(slot, attendance_date, faculty_id):
                    raise ValueError(
                        "This lecture is not assigned to you."
                    )

                # Lock the lecture to coordinate attendance marking.
                lecture = (
                    LectureEntry.objects.select_for_update()
                    .filter(
                        timetable_slot_id=slot.id,
                        lecture_date=attendance_date,
                        faculty_id=faculty_id,
                        isActive=True,
                        og_code=og_code,
                    )
                    .first()
                )

                if lecture is None:
                    raise ValueError(
                        "Save the lecture entry before marking attendance."
                    )

                attendances = list(
                    CandidateAttendance.objects.select_for_update()
                    .filter(
                        candidate_id__in=candidate_ids,
                        timetable_slot_id=str(slot.id),
                        academic_year_id=str(lecture.academic_year_id),
                        course_id=str(lecture.course_id),
                        class_id=str(lecture.class_id),
                        semester_id=str(lecture.semester_id),
                        faculty_id=faculty_id,
                        attendance_date=attendance_date,
                        isActive=True,
                        og_code=og_code,
                    )
                    .order_by("id")
                )

                if {row.candidate_id for row in attendances} != set(candidate_ids):
                    raise ValueError(
                        "Student attendance was not initialized "
                        "for this lecture."
                    )

                new_status = values["attendance_status"]
                now = timezone.now()
                results = []
                for attendance in attendances:
                    previous_status = (
                        "ABSENT" if attendance.absent else "PRESENT"
                    )

                    attendance.absent = new_status == "ABSENT"
                    attendance.updatedBy = faculty_id
                    attendance.updatedAt = now
                    attendance.save(update_fields=[
                        "absent",
                        "updatedBy",
                        "updatedAt",
                    ])

                    # Append a new log for every successful marking action.
                    # Do not update an existing log.
                    log = LectureAttendanceDetail.objects.create(
                        attendance_session_id=attendance.id,
                        student_id=attendance.candidate_id,
                        attendance_status=new_status,
                        marked_by=faculty_id,
                        remarks=values.get("remarks"),
                        isActive=True,
                        og_code=og_code,
                        createdBy=faculty_id,
                    )

                    results.append({
                        "attendance_id": attendance.id,
                        "lecture_entry_id": lecture.id,
                        "candidate_id": attendance.candidate_id,
                        "timetable_slot_id": attendance.timetable_slot_id,
                        "attendance_date": attendance_date.isoformat(),
                        "previous_status": previous_status,
                        "attendance_status": new_status,
                        "absent": attendance.absent,
                        "log_id": log.id,
                        "marked_at": log.marked_at.isoformat(),
                    })

        except ValueError as exc:
            return self._respond(request, 0, str(exc))

        return self._respond(
            request,
            1,
            "Attendance marked successfully.",
            results if bulk else results[0],
        )
def _require_admin(request, message='You are not allowed to perform this action.'):
    applicant = _requesting_admin(request)
    if applicant is None:
        return None, None, _error_response(request, 'logged in user not found')
    if not _is_admin_user(applicant):
        return None, None, _error_response(request, message)
    return applicant, None, None


def _enrich_allotment_item(item):
    leave_type_id = item.get('leave_type_id')
    ltype = LeaveType.objects.filter(id=leave_type_id).first()
    item['leave_type_name'] = ltype.leave_type_name if ltype else None

    designation_id = item.get('designation_id')
    des = Designation.objects.filter(id=designation_id).first()
    item['designation_name'] = des.role_name if des else None

    academic_year_id = item.get('academic_year_id')
    year = AcademicYear.objects.filter(id=academic_year_id).first()
    item['academic_year_name'] = year.academic_year_name if year else None
    return item


class AddLeaveType(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        admin, _, err = _require_admin(request)
        if err:
            return err

        leave_type_name = (request_data.get('leave_type_name') or '').strip()
        if leave_type_name == "":
            return _error_response(request, 'leave_type_name is required.')
        if LeaveType.objects.filter(leave_type_name__iexact=leave_type_name,og_code=str(request.user.og_code)).exists():
            return _error_response(request, 'Leave type already exists.')

        data = {
            'leave_type_name': leave_type_name,
            'units': request_data.get('units') or 'Days',
            'description': request_data.get('description'),
            'is_paid': request_data.get('is_paid'),
            'og_code': request.user.og_code,
            'createdBy': str(admin.id),
        }
        serializer = LeaveTypeSerializer(data=data)
        if serializer.is_valid():
            serializer.save()
            return _final_response(request, {
                "n": 1,
                'msg': 'Leave type added successfully.',
                'data': serializer.data
            })
        return _error_response(request, 'Leave type not added.', serializer.errors)


class LeaveTypeList(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def get(self, request):
        return self._respond(request, request.GET)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        return self._respond(request, request_data)

    def _respond(self, request, request_data):
        if _requesting_admin(request) is None:
            return _error_response(request, 'logged in user not found')
        qs = LeaveType.objects.filter(isActive=True, og_code=request.user.og_code)
        show_inactive = request_data.get('show_inactive')
        if str(show_inactive).lower() in ('1', 'true'):
            qs = LeaveType.objects.filter(og_code=request.user.og_code)
        result = LeaveTypeSerializer(qs.order_by('id'), many=True).data
        return _final_response(request, {
            "n": 1,
            'msg': 'Leave type list found successfully.',
            'data': result
        })


class UpdateLeaveType(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        admin, _, err = _require_admin(request)
        if err:
            return err

        type_id = positive_record_id(request_data.get('id'))
        if type_id is None:
            return _error_response(request, 'id is required.')
        type_obj = LeaveType.objects.filter(id=type_id, isActive=True, og_code=request.user.og_code).first()
        if type_obj is None:
            return _error_response(request, 'Leave type not found.')

        data = {}
        if 'leave_type_name' in request_data:
            new_name = (request_data.get('leave_type_name') or '').strip()
            if new_name == "":
                return _error_response(request, 'leave_type_name cannot be empty.')
            if LeaveType.objects.filter(leave_type_name__iexact=new_name).exclude(id=type_obj.id).exists():
                return _error_response(request, 'Leave type already exists.')
            if new_name != type_obj.leave_type_name and LeaveApplication.objects.filter(
                og_code=request.user.og_code, leave_type__iexact=type_obj.leave_type_name,
            ).exists():
                return _error_response(request, "This leave type is already used. Add a new type to change its name.")
            data['leave_type_name'] = new_name
        if 'units' in request_data:
            data['units'] = request_data.get('units') or 'Days'
        if 'description' in request_data:
            data['description'] = request_data.get('description')
        if 'is_paid' in request_data:
            data['is_paid'] = request_data.get('is_paid')
        if 'isActive' in request_data:
            data['isActive'] = True if str(request_data.get('isActive')).lower() in ('1', 'true') else False

        serializer = LeaveTypeSerializer(type_obj, data=data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return _final_response(request, {
                "n": 1,
                'msg': 'Leave type updated successfully.',
                'data': serializer.data
            })
        return _error_response(request, 'Leave type not updated.', serializer.errors)


class DeleteLeaveType(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        admin, _, err = _require_admin(request)
        if err:
            return err

        type_id = positive_record_id(request_data.get('id'))
        if type_id is None:
            return _error_response(request, 'id is required.')
        type_obj = LeaveType.objects.filter(id=type_id, isActive=True, og_code=request.user.og_code).first()
        if type_obj is None:
            return _error_response(request, 'Leave type not found.')
        type_obj.isActive = False
        type_obj.save()
        return _final_response(request, {
            "n": 1,
            'msg': 'Leave type deleted successfully.',
            'data': {}
        })


class AddLeaveAllotment(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        admin, _, err = _require_admin(request)
        if err:
            return err

        leave_type_id = positive_record_id(request_data.get('leave_type_id'))
        designation_id = positive_record_id(request_data.get('designation_id'))
        academic_year_id = positive_record_id(request_data.get('academic_year_id'))
        if leave_type_id is None:
            return _error_response(request, 'leave_type_id is required.')
        if designation_id is None:
            return _error_response(request, 'designation_id is required.')
        if academic_year_id is None:
            return _error_response(request, 'academic_year_id is required.')

        if not LeaveType.objects.filter(id=leave_type_id, isActive=True, og_code=request.user.og_code).exists():
            return _error_response(request, 'Leave type not found.')
        if Designation.objects.filter(id=designation_id, og_code=request.user.og_code).count() == 0:
            return _error_response(request, 'Designation not found.')
        if AcademicYear.objects.filter(id=academic_year_id, og_code=request.user.og_code).count() == 0:
            return _error_response(request, 'Academic year not found.')
        if LeaveTypeAllotment.objects.filter(
                leave_type_id=leave_type_id, designation_id=designation_id,
                academic_year_id=academic_year_id).exists():
            return _error_response(request, 'Allotment already exists for this type, designation and academic year.')

        try:
            allowed = float(request_data.get('allowed') or 0)
            opening = float(request_data.get('opening_balance') or 0)
            carry = float(request_data.get('carry_forward_cap') or 0)
            if min(allowed, opening, carry) < 0:
                return _error_response(request, 'Leave counts and carry-forward cap must be non-negative.')
        except (TypeError, ValueError):
            return _error_response(request, 'allowed and opening_balance must be numbers.')

        serializer = LeaveTypeAllotmentSerializer(data={
            'leave_type_id': leave_type_id,
            'designation_id': designation_id,
            'academic_year_id': academic_year_id,
            'allowed': allowed,
            'opening_balance': opening,
            'carry_forward_cap': carry,
            'og_code': request.user.og_code,
            'createdBy': str(admin.id),
        })
        if serializer.is_valid():
            serializer.save()
            item = serializer.data.copy()
            _enrich_allotment_item(item)
            return _final_response(request, {
                "n": 1,
                'msg': 'Leave allotment added successfully.',
                'data': item
            })
        return _error_response(request, 'Leave allotment not added.', serializer.errors)


class LeaveAllotmentList(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def get(self, request):
        return self._respond(request, request.GET)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        return self._respond(request, request_data)

    def _respond(self, request, request_data):
        if _requesting_admin(request) is None:
            return _error_response(request, 'logged in user not found')
        qs = LeaveTypeAllotment.objects.filter(isActive=True, og_code=request.user.og_code)
        designation_id = request_data.get('designation_id')
        if designation_id not in (None, ""):
            qs = qs.filter(designation_id=designation_id)
        academic_year_id = request_data.get('academic_year_id')
        if academic_year_id not in (None, ""):
            qs = qs.filter(academic_year_id=academic_year_id)
        leave_type_id = request_data.get('leave_type_id')
        if leave_type_id not in (None, ""):
            qs = qs.filter(leave_type_id=leave_type_id)

        result = []
        for item in LeaveTypeAllotmentSerializer(qs.order_by('designation_id', 'academic_year_id', 'id'), many=True).data:
            _enrich_allotment_item(item)
            result.append(item)
        return _final_response(request, {
            "n": 1,
            'msg': 'Leave allotment list found successfully.',
            'data': result
        })


class UpdateLeaveAllotment(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        admin, _, err = _require_admin(request)
        if err:
            return err

        allot_id = positive_record_id(request_data.get('id'))
        if allot_id is None:
            return _error_response(request, 'id is required.')
        allot_obj = LeaveTypeAllotment.objects.filter(id=allot_id, isActive=True,og_code=str(request.user.og_code)).first()
        if allot_obj is None:
            return _error_response(request, 'Leave allotment not found.')

        data = {}
        for field, checker in (('leave_type_id', LeaveType), ('designation_id', Designation), ('academic_year_id', AcademicYear)):
            if field in request_data and request_data.get(field) not in (None, ""):
                record_id = positive_record_id(request_data.get(field))
                if record_id is None or not checker.objects.filter(
                    pk=record_id, og_code=request.user.og_code, isActive=True,
                ).exists():
                    return _error_response(request, '%s not found.' % field)
                data[field] = record_id
        for field in ('allowed', 'opening_balance', 'carry_forward_cap'):
            if field in request_data and request_data.get(field) not in (None, ""):
                try:
                    data[field] = float(request_data.get(field))
                    if data[field] < 0:
                        return _error_response(request, f'{field} must be non-negative.')
                except (TypeError, ValueError):
                    return _error_response(request, '%s must be a number.' % field)
        if 'isActive' in request_data:
            data['isActive'] = True if str(request_data.get('isActive')).lower() in ('1', 'true') else False

        dup = LeaveTypeAllotment.objects.filter(
            leave_type_id=data.get('leave_type_id', allot_obj.leave_type_id),
            designation_id=data.get('designation_id', allot_obj.designation_id),
            academic_year_id=data.get('academic_year_id', allot_obj.academic_year_id),og_code=str(request.user.og_code),
        ).exclude(id=allot_obj.id)
        if dup.exists():
            return _error_response(request, 'Allotment already exists for this type, designation and academic year.')

        serializer = LeaveTypeAllotmentSerializer(allot_obj, data=data, partial=True)
        if serializer.is_valid():
            serializer.save()
            item = serializer.data.copy()
            _enrich_allotment_item(item)
            return _final_response(request, {
                "n": 1,
                'msg': 'Leave allotment updated successfully.',
                'data': item
            })
        return _error_response(request, 'Leave allotment not updated.', serializer.errors)


class DeleteLeaveAllotment(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        admin, _, err = _require_admin(request)
        if err:
            return err

        allot_id = positive_record_id(request_data.get('id'))
        if allot_id is None:
            return _error_response(request, 'id is required.')
        allot_obj = LeaveTypeAllotment.objects.filter(id=allot_id, isActive=True,og_code=str(request.user.og_code)).first()
        if allot_obj is None:
            return _error_response(request, 'Leave allotment not found.')
        allot_obj.isActive = False
        allot_obj.save()
        return _final_response(request, {
            "n": 1,
            'msg': 'Leave allotment deleted successfully.',
            'data': {}
        })


class MyLeaveBalance(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        data, error = handle_request_body(request)
        if error:
            return error
        employee = _requesting_admin(request)
        if employee is None:
            return _error_response(request, "An employee designation is required for leave balances.")
        years = leave_years(employee.og_code)
        year = years.filter(pk=data["academic_year_id"]).first() if data.get("academic_year_id") else (
            years.filter(start_date__lte=staff_today(), end_date__gte=staff_today()).last()
        )
        if year is None:
            return _error_response(request, "No configured academic year covers the selected date.")
        return _final_response(request, {"n": 1, "data": leave_balances(employee, year), "msg": "Leave balances loaded."})
