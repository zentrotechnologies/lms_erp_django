import calendar
import csv
import io
from contextlib import nullcontext
from itertools import islice
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from adminauth.models import UserAdmin
from adminauth.portal import PortalView, is_portal_admin, person_name
from helpers.college_scope import use_scope

from .policy import payment_on, policy
from .leave_payments import UNPAID_LEAVE, leave_type_on
from .models import AttendanceHoliday, FacultyAttendance, FacultySalaryRate, LeaveApplication, LeaveType


STAFF_TIME_ZONE = ZoneInfo(getattr(settings, "STAFF_ATTENDANCE_TIME_ZONE", "Asia/Kolkata"))


def staff_today(now=None):
    return timezone.localdate(now, STAFF_TIME_ZONE)


class Coordinates(serializers.Serializer):
    latitude = serializers.DecimalField(max_digits=10, decimal_places=7, min_value=Decimal("-90"), max_value=Decimal("90"))
    longitude = serializers.DecimalField(max_digits=10, decimal_places=7, min_value=Decimal("-180"), max_value=Decimal("180"))


def location_values(values):
    return {key: float(value) for key, value in values.items()}


def attendance_entry(row):
    return {
        "date": row.attendance_date, "check_in": row.check_in, "check_out": row.check_out,
        "check_in_location": row.check_in_location, "check_out_location": row.check_out_location,
        "total_hours": row.total_hours,
    }


class StaffPunch(PortalView):
    def staff(self, request):
        if not isinstance(request.user, UserAdmin) or not (request.user.role == 5 or is_portal_admin(request.user)):
            raise PermissionDenied()
        return request.user

    def get(self, request):
        user = self.staff(request)
        employee = user
        if employee_id := request.query_params.get("faculty_id"):
            require_admin(request)
            employee_id = serializers.UUIDField().run_validation(employee_id)
            employee = UserAdmin.objects.filter(pk=employee_id, og_code=user.og_code, isActive=True).first()
            if employee is None:
                raise serializers.ValidationError({"msg": "Staff member not found."})
        records = (
            FacultyAttendance._base_manager if user.role == 2 and employee.pk == user.pk
            else FacultyAttendance.objects
        )
        rows = records.filter(
            attendance_org(user.og_code), faculty_id=str(employee.id), isActive=True,
        ).order_by("-attendance_date", "-id")
        today = staff_today()
        current = rows.filter(attendance_date=today).first()
        query = request.query_params
        supplied = [key for key in ("date", "month", "year") if query.get(key)]
        if len(supplied) > 1:
            raise serializers.ValidationError({"msg": "Select either a date, a month, or a year."})
        if query.get("date"):
            rows = rows.filter(attendance_date=serializers.DateField().run_validation(query["date"]))
        elif query.get("month"):
            month = serializers.DateField(input_formats=["%Y-%m"]).run_validation(query["month"])
            rows = rows.filter(attendance_date__year=month.year, attendance_date__month=month.month)
        elif query.get("year"):
            year = serializers.IntegerField(min_value=1, max_value=9999).run_validation(query["year"])
            rows = rows.filter(attendance_date__year=year)
        else:
            rows = rows[:30]
        return Response({"n": 1, "data": [attendance_entry(row) for row in rows], "today": today,
                         "today_record": attendance_entry(current) if current else None})

    @transaction.atomic
    def post(self, request):
        user = self.staff(request)
        action = serializers.ChoiceField(("check_in", "check_out")).run_validation(request.data.get("action"))
        location = Coordinates(data=request.data.get("location"))
        location.is_valid(raise_exception=True)
        # The organization admin's own punch remains the same when they switch college workspaces.
        with use_scope(None) if user.role == 2 else nullcontext():
            return self.record_punch(user, action, location.validated_data)

    def record_punch(self, user, action, location):
        now = timezone.now()
        today = staff_today(now)
        UserAdmin.objects.select_for_update().get(pk=user.pk, og_code=user.og_code)
        rows = FacultyAttendance.objects.filter(
            attendance_org(user.og_code), faculty_id=str(user.id), attendance_date=today,
        )
        record = rows.first()
        if record is None:
            if action == "check_out":
                raise serializers.ValidationError({"msg": "Check in before checking out."})
            record = FacultyAttendance(faculty_id=str(user.id), attendance_date=today, createdBy=str(user.id))
        if getattr(record, action):
            raise serializers.ValidationError({"msg": "This punch has already been recorded for today."})
        if action == "check_out" and (not record.check_in or now <= record.check_in):
            raise serializers.ValidationError({"msg": "Check out must follow check in."})
        setattr(record, action, now)
        setattr(record, action + "_location", location_values(location))
        if record.check_out:
            record.total_hours = Decimal(str((record.check_out - record.check_in).total_seconds() / 3600)).quantize(Decimal("0.01"))
        record.og_code = user.og_code
        record.isActive = True
        record.updatedBy = str(user.id)
        record.save()
        return Response({"n": 1, "msg": "Check-in recorded." if action == "check_in" else "Check-out recorded.",
                         "data": attendance_entry(record)})


def attendance_org(org):
    return Q(og_code=org) | Q(og_code__isnull=True)


def require_admin(request):
    if not is_portal_admin(request.user):
        raise PermissionDenied()
    return request.user


ATTENDANCE_IMPORT_HEADERS = (
    "employee_code", "attendance_date", "check_in", "check_out",
    "check_in_latitude", "check_in_longitude", "check_out_latitude", "check_out_longitude",
)


def attendance_import_rows(upload):
    if upload.name.lower().endswith(".xlsx"):
        try:
            workbook = load_workbook(upload, read_only=True, data_only=True)
        except KeyError as error:
            raise ValueError("The workbook is missing required files.") from error
        try:
            sheet = workbook.active
            if sheet is None:
                return []
            rows = sheet.iter_rows(max_col=len(ATTENDANCE_IMPORT_HEADERS), values_only=True)
            headers = tuple(next(rows, ()))
            if headers != ATTENDANCE_IMPORT_HEADERS:
                raise ValueError("Invalid worksheet headers")
            return [
                {key: (value.date() if key == "attendance_date" and isinstance(value, datetime) else value)
                 for key, value in zip(headers, row)}
                for row in islice(rows, 2001) if any(value is not None for value in row)
            ]
        finally:
            workbook.close()
    reader = csv.DictReader(io.StringIO(upload.read().decode("utf-8-sig")), strict=True)
    if not reader.fieldnames or not set(ATTENDANCE_IMPORT_HEADERS).issubset(reader.fieldnames):
        raise ValueError("Invalid CSV headers")
    return list(islice(reader, 2001))


class ImportAttendanceRow(serializers.Serializer):
    employee_code = serializers.CharField(max_length=255)
    attendance_date = serializers.DateField()
    check_in = serializers.TimeField()
    check_out = serializers.TimeField()
    check_in_location = Coordinates()
    check_out_location = Coordinates()

    def validate(self, values):
        if values["attendance_date"] > staff_today():
            raise serializers.ValidationError("Attendance date cannot be in the future.")
        if values["check_out"] <= values["check_in"]:
            raise serializers.ValidationError("Check-out must be after check-in.")
        return values


class StaffAttendanceImport(PortalView):
    @transaction.atomic
    def post(self, request):
        admin = require_admin(request)
        upload = request.FILES.get("file")
        if upload is None or upload.size > 2 * 1024 * 1024:
            raise serializers.ValidationError({"msg": "Choose a CSV or Excel file of at most 2 MB."})
        try:
            rows = attendance_import_rows(upload)
        except (ValueError, csv.Error, BadZipFile, InvalidFileException):
            raise serializers.ValidationError({"msg": "Use the sample Excel or a UTF-8 CSV with the expected headers."})
        if not 1 <= len(rows) <= 2000:
            raise serializers.ValidationError({"msg": "The upload must contain 1 to 2,000 attendance rows."})

        parsed = []
        for line, row in enumerate(rows, start=2):
            item = ImportAttendanceRow(data={
                **row, "check_in_location": {key: row.get("check_in_" + key) for key in ("latitude", "longitude")},
                "check_out_location": {key: row.get("check_out_" + key) for key in ("latitude", "longitude")},
            })
            if not item.is_valid():
                return Response({"n": 0, "msg": f"Invalid attendance on row {line}.", "errors": item.errors}, status=400)
            parsed.append((line, item.validated_data))

        by_code = {}
        for faculty in UserAdmin.objects.select_for_update().filter(
            role=5, isActive=True, deactivate=False, og_code=admin.og_code,
            employee_code__in={row["employee_code"] for _, row in parsed},
        ).order_by("id"):
            by_code.setdefault(faculty.employee_code, []).append(faculty)
        seen = set()
        records = []
        for line, row in parsed:
            matches = by_code.get(row["employee_code"], [])
            if len(matches) != 1:
                raise serializers.ValidationError({"msg": f"Faculty employee code is missing or ambiguous on row {line}."})
            faculty_id = str(matches[0].id)
            day = row["attendance_date"]
            key = faculty_id, day
            if key in seen or FacultyAttendance.objects.filter(faculty_id=faculty_id, attendance_date=day).exists():
                raise serializers.ValidationError({"msg": f"Attendance already exists for the faculty member on row {line}."})
            seen.add(key)
            check_in = timezone.make_aware(datetime.combine(day, row["check_in"]), STAFF_TIME_ZONE)
            check_out = timezone.make_aware(datetime.combine(day, row["check_out"]), STAFF_TIME_ZONE)
            records.append(FacultyAttendance(
                faculty_id=faculty_id, attendance_date=day, check_in=check_in, check_out=check_out,
                check_in_location=location_values(row["check_in_location"]), check_out_location=location_values(row["check_out_location"]),
                og_code=admin.og_code, createdBy=str(admin.id),
                total_hours=Decimal(str((check_out - check_in).total_seconds() / 3600)).quantize(Decimal("0.01")),
            ))
        FacultyAttendance.objects.bulk_create(records)
        return Response({"n": 1, "msg": f"Imported {len(records)} staff attendance records."})


def monthly_salary_field():
    return serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal(0))


def save_salary_rate(employee, month, amount, actor):
    return FacultySalaryRate.objects.update_or_create(
        faculty_id=employee.id, effective_month=month, og_code=employee.og_code,
        defaults={"monthly_amount": amount, "isActive": True, "updatedBy": str(actor.id)},
    )


class StaffPayroll(PortalView):
    def faculty_month(self, request, payload):
        admin = require_admin(request)
        faculty_id = serializers.UUIDField().run_validation(payload.get("faculty_id"))
        month = serializers.DateField(input_formats=["%Y-%m"]).run_validation(payload.get("month")).replace(day=1)
        faculty = UserAdmin.objects.filter(pk=faculty_id, role__in=(1, 2, 3, 4, 5), isActive=True, og_code=admin.og_code).first()
        if faculty is None:
            raise serializers.ValidationError({"msg": "Staff member not found."})
        return admin, faculty, month

    def post(self, request):
        admin = require_admin(request)
        if "leave_type_id" in request.data:
            leave_type_id = serializers.IntegerField(min_value=1).run_validation(request.data.get("leave_type_id"))
            paid = serializers.BooleanField().run_validation(request.data.get("is_paid"))
            updated = LeaveType.objects.filter(pk=leave_type_id, isActive=True, og_code=admin.og_code).update(is_paid=paid)
            if not updated:
                raise serializers.ValidationError({"msg": "Leave type not found."})
            return Response({"n": 1, "msg": "Leave pay setting saved."})
        admin, faculty, month = self.faculty_month(request, request.data)
        amount = monthly_salary_field().run_validation(request.data.get("monthly_amount"))
        save_salary_rate(faculty, month, amount, admin)
        return Response({"n": 1, "msg": "Monthly salary rate saved."})

    def get(self, request):
        admin = require_admin(request)
        leave_types = list(LeaveType.objects.filter(isActive=True, og_code=admin.og_code)
                           .order_by("leave_type_name").values("id", "leave_type_name", "is_paid"))
        if not request.query_params.get("faculty_id"):
            return Response({"n": 1, "data": {"leave_types": leave_types}})
        admin, faculty, month = self.faculty_month(request, request.query_params)
        return Response({"n": 1, "data": payroll_summary(faculty, month, leave_types)})


def payroll_summary(faculty, month, leave_types=None):
    if leave_types is None:
        leave_types = list(LeaveType.objects.filter(isActive=True, og_code=faculty.og_code)
                           .order_by("leave_type_name").values("id", "leave_type_name", "is_paid"))
    month_days = calendar.monthrange(month.year, month.month)[1]
    end = min(month.replace(day=month_days), staff_today() - timedelta(days=1))
    rate = FacultySalaryRate.objects.filter(
        faculty_id=faculty.id, og_code=faculty.og_code, effective_month__lte=month, isActive=True,
    ).order_by("-effective_month").first()
    holidays = set(AttendanceHoliday.objects.filter(
        attendance_org(faculty.og_code), isActive=True, holiday_date__range=(month, end),
    ).values_list("holiday_date", flat=True))
    punches = {row.attendance_date: row for row in FacultyAttendance.objects.filter(
        attendance_org(faculty.og_code), faculty_id=str(faculty.id), isActive=True, attendance_date__range=(month, end),
    )}
    leaves = list(LeaveApplication.objects.filter(
        applicant_id=str(faculty.id), isActive=True, og_code=faculty.og_code, status__iexact="APPROVED",
        start_date__lte=end, end_date__gte=month,
    ).order_by("id"))
    paid_by_type = {}
    for row in leave_types:
        paid_by_type[str(row["id"])] = paid_by_type[row["leave_type_name"].casefold()] = row["is_paid"]
    rows = []
    unconfigured = set()
    day = month
    while day <= end:
        punch = punches.get(day)
        days_paid = Decimal(0)
        if day in holidays or day.weekday() >= 5:
            status, days_paid = ("Holiday" if day in holidays else "Weekly off"), Decimal(1)
        elif leave := next((row for row in leaves if row.start_date <= day <= row.end_date), None):
            leave_type = leave_type_on(leave, day)
            paid = False if leave_type == UNPAID_LEAVE else paid_by_type.get(leave_type.casefold())
            is_half_day = "half" in leave.day_type.casefold()
            work_credit = Decimal("0.5") if is_half_day and punch and punch.check_in and punch.check_out else Decimal(0)
            approved = payment_on(leave, day)
            if approved is not None:
                days_paid = work_credit + approved
                status = "Unpaid leave" if not approved else ("Paid leave" if is_half_day or approved == 1 else "Partly paid leave")
            elif policy(leave_type) == "deduct":
                status, days_paid = "Unpaid leave", work_credit
            elif paid is None:
                unconfigured.add(leave_type)
                status = "Leave pay setting required"
            elif paid:
                status, days_paid = "Paid leave", work_credit + (Decimal("0.5") if is_half_day else Decimal(1))
            else:
                status, days_paid = "Unpaid leave", work_credit
        elif punch and punch.check_in and punch.check_out:
            status, days_paid = "Present", Decimal(1)
        else:
            status = "Missing check-out" if punch and punch.check_in else "Absent"
        rows.append({"date": day, "status": status, "paid_days": days_paid})
        day += timedelta(days=1)
    paid_days = sum((row["paid_days"] for row in rows), Decimal(0))
    amount = None if rate is None or unconfigured else (rate.monthly_amount * paid_days / month_days).quantize(Decimal("0.01"))
    return {
        "faculty_name": person_name(faculty), "month_days": month_days, "rows": rows, "paid_days": paid_days,
        "monthly_amount": rate.monthly_amount if rate else None, "calculated_amount": amount,
        "missing_leave_types": sorted(unconfigured), "leave_types": leave_types,
    }
