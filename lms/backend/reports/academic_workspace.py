from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from uuid import UUID

from django.db.models import Count, Q
from django.http import FileResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from adminauth.access_policy import department_courses, has_department_menu
from helpers.college_scope import CollegeScope, current_scope, use_scope

from adminauth.models import UserAdmin
from adminauth.portal import PortalView, is_portal_admin, person_name
from attendance.models import CandidateAttendance, AttendanceHoliday, FacultyAttendance, LeaveApplication
from attendance.staff_workspace import ATTENDANCE_IMPORT_HEADERS, STAFF_TIME_ZONE, attendance_org, payroll_summary, staff_today
from candidate.models import AdmissionApplication, Candidate
from course.models import Course, LessonPlan, LessonPlanUnit, LessonPlanExecution, Subject
from course.views import BulkUploadLessonPlan, BulkUploadLessonPlanLectures
from master.models import AcademicYear, ClassGroup, Semester


def excel_response(name, headers, rows):
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = name[:31]
    sheet.append(list(headers))
    for row in rows:
        sheet.append(list(row))
        for cell in sheet[sheet.max_row]:
            if cell.data_type == "f":
                cell.data_type = "s"
    for cell in sheet[1]:
        cell.font = Font(color="FFFFFF", bold=True)
        cell.fill = PatternFill("solid", fgColor="174768")
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    for index, title in enumerate(headers, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = min(max(len(title) + 5, 18), 36)
    output = BytesIO()
    workbook.save(output)
    output.seek(0)
    return FileResponse(output, as_attachment=True, filename=name.lower().replace(" ", "-") + ".xlsx",
                        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def scope_filters(query, class_key):
    result = {}
    for key in ("academic_year_id", "course_id", "class_id"):
        if query.get(key):
            result[class_key if key == "class_id" else key] = serializers.IntegerField(
                min_value=1, max_value=2**63 - 1
            ).run_validation(query[key])
    return result


def course_labels(org):
    courses = dict(Course.objects.filter(og_code=org).values_list("id", "course_name"))
    classes = {pk: f"{name} {division or ''}".strip() for pk, name, division in
               ClassGroup.objects.filter(og_code=org).values_list("id", "class_name", "division")}
    years = dict(AcademicYear.objects.filter(og_code=org).values_list("id", "academic_year_name"))
    return courses, classes, years


def admissions_report(user, query):
    filters = {name: str(value) for name, value in scope_filters(query, "class_group_id").items()}
    admissions = list(AdmissionApplication.objects.filter(og_code=user.og_code, isActive=True, **filters)
                      .order_by("-createdAt", "-id"))
    candidates = {}
    for row in admissions:
        try:
            candidates[row.candidate_id] = UUID(str(row.candidate_id))
        except ValueError:
            continue
    roster = {str(person.id): person for person in Candidate.objects.filter(
        og_code=user.og_code, pk__in=candidates.values(), isActive=True,
    )}
    courses, classes, years = ({str(key): value for key, value in lookup.items()} for lookup in course_labels(user.og_code))
    headers = ("Application", "Student", "Admission number", "Academic year", "Course", "Class", "Status", "Submitted")
    rows = []
    for item in admissions:
        candidate = roster.get(item.candidate_id)
        if candidate is None:
            continue
        status = item.admission_confirmation_status
        # Student Admission reviews update the candidate status, while other admission flows confirm the application.
        if not status or status.casefold() == "pending":
            status = candidate.admission_status or status
        rows.append([
            item.application_number, person_name(candidate), candidate.admission_number,
            years.get(item.academic_year_id), courses.get(item.course_id), classes.get(item.class_group_id),
            status, item.submitted_at.date() if item.submitted_at else None,
        ])
    return "Admissions Report", headers, rows, ""


def student_report(user, query):
    filters = {k: str(v) for k, v in scope_filters(query, "class_id").items()}
    records = CandidateAttendance.objects.filter(
        Q(updatedAt__isnull=False) | Q(absent=False), og_code=user.og_code, isActive=True, **filters,
    )
    if not is_portal_admin(user):
        allowed = department_courses(user).values_list("pk", flat=True)
        records = records.filter(course_id__in=[str(pk) for pk in allowed])
    if query.get("subject"):
        matches = Subject.objects.filter(og_code=user.og_code, subject_name__icontains=query["subject"])
        records = records.filter(subject_id__in=[str(pk) for pk in matches.values_list("id", flat=True)])
    keys = ["academic_year_id", "course_id", "class_id", "semester_id"]
    by_subject = query.get("group") != "class"
    if by_subject:
        keys.append("subject_id")
    keys.append("candidate_id")
    grouped = list(records.values(*keys).annotate(total=Count("id"), present=Count("id", filter=Q(absent=False))).order_by(*keys))
    ids = set()
    for row in grouped:
        try:
            ids.add(UUID(str(row["candidate_id"])))
        except ValueError:
            continue
    students = {str(c.pk): c for c in Candidate.objects.filter(og_code=user.og_code, pk__in=ids, isActive=True)}
    courses, classes, years = ({str(k): v for k, v in lookup.items()} for lookup in course_labels(user.og_code))
    semesters = {str(k): v for k, v in Semester.objects.values_list("pk", "semester_name")}
    subjects = {str(k): v for k, v in Subject.objects.filter(og_code=user.og_code).values_list("pk", "subject_name")}
    headers = ["Academic year", "Course", "Class", "Semester"] + (["Subject"] if by_subject else [])
    headers += ["Roll number", "Student", "Lectures", "Present", "Absent", "Attendance %"]
    rows = []
    for row in grouped:
        student = students.get(row["candidate_id"])
        if not student:
            continue
        total, present = row["total"], row["present"]
        labels = [years.get(row["academic_year_id"]), courses.get(row["course_id"]),
                  classes.get(row["class_id"]), semesters.get(row["semester_id"])]
        if by_subject:
            labels.append(subjects.get(row["subject_id"]))
        rows.append(labels + [student.roll_number, person_name(student), total, present, total - present,
                              round(100 * present / total, 2)])
    return "Student Attendance", headers, rows, "Includes marked lectures only."


def syllabus_report(user, query):
    plans = LessonPlan.objects.filter(
        og_code=user.og_code, isActive=True, **scope_filters(query, "class_id"),
    )
    if query.get("subject"):
        plans = plans.filter(subject_id__in=Subject.objects.filter(
            og_code=user.og_code, subject_name__icontains=query["subject"]).values("id"))
    if not is_portal_admin(user):
        staff = UserAdmin.objects.filter(og_code=user.og_code, department_id=user.department_id, role=5, isActive=True) if user.department_id else UserAdmin.objects.none()
        plans = plans.filter(prepared_by__in=[str(member) for member in staff.values_list("pk", flat=True)])
        if current_scope():
            plans = plans.filter(course_id__in=department_courses(user))
    plans = list(plans.order_by("academic_year_id", "course_id", "class_id", "semester_id", "subject_id", "id"))
    ids = [plan.id for plan in plans]
    unit_counts = {row["lesson_plan_id"]: row for row in LessonPlanUnit.objects.filter(
        lesson_plan_id__in=ids, og_code=user.og_code, isActive=True,
    ).order_by().values("lesson_plan_id").annotate(
        total=Count("id"), complete=Count("id", filter=Q(status="COMPLETE")),
        incomplete=Count("id", filter=Q(status="INCOMPLETE")),
    )}
    lectures_by_plan = defaultdict(set)
    for plan_id, lecture_id in LessonPlanExecution.objects.filter(
        og_code=user.og_code, isActive=True, lesson_plan_id__in=ids, lecture_entry_id__isnull=False,
    ).order_by().values_list("lesson_plan_id", "lecture_entry_id").distinct():
        lectures_by_plan[plan_id].add(lecture_id)
    grouped = {}
    for plan in plans:
        key = (plan.academic_year_id, plan.course_id, plan.class_id, plan.semester_id, plan.subject_id)
        row = grouped.setdefault(key, {"planned": 0, "units": 0, "complete": 0, "incomplete": 0, "conducted": set()})
        counts = unit_counts.get(plan.id, {})
        row["planned"] += plan.total_planned_lectures
        row["units"] += counts.get("total", 0)
        row["complete"] += counts.get("complete", 0)
        row["incomplete"] += counts.get("incomplete", 0)
        row["conducted"].update(lectures_by_plan[plan.id])
    courses, classes, years = course_labels(user.og_code)
    semesters = dict(Semester.objects.values_list("id", "semester_name"))
    subjects = {pk: f"{code} · {name}" for pk, code, name in Subject.objects.filter(og_code=user.og_code)
                .values_list("id", "subject_code", "subject_name")}
    headers = ("Academic year", "Course", "Class", "Semester", "Subject", "Planned lectures", "Conducted",
               "Units", "Complete", "Incomplete", "Pending", "Completion %")
    rows = [[years.get(year), courses.get(course), classes.get(group), semesters.get(semester), subjects.get(subject),
             data["planned"], len(data["conducted"]), data["units"], data["complete"], data["incomplete"],
             data["units"] - data["complete"] - data["incomplete"],
             round(data["complete"] * 100 / data["units"], 2) if data["units"] else 0]
            for (year, course, group, semester, subject), data in grouped.items()]
    return "Class and Course Syllabus Report", headers, rows, ""


def attendance_report(user, query):
    dates = serializers.DateField()
    start = dates.run_validation(query.get("from_date"))
    end = dates.run_validation(query.get("to_date"))
    if end < start or end > staff_today() or (end - start).days > 92:
        raise serializers.ValidationError({"msg": "Select a date range of up to 93 days ending today or earlier."})
    staff = UserAdmin.objects.filter(og_code=user.og_code, role__in=(1, 2, 3, 4, 5), isActive=True).order_by("first_name", "last_name", "id")
    if not is_portal_admin(user):
        staff = staff.filter(department_id=user.department_id, role=5, deactivate=False)
    if query.get("faculty_id"):
        staff = staff.filter(pk=serializers.UUIDField().run_validation(query["faculty_id"]))
    staff = list(staff)
    ids = [str(employee.id) for employee in staff]
    punches = {(row.faculty_id, row.attendance_date): row for row in FacultyAttendance.objects.filter(
        attendance_org(user.og_code), isActive=True, faculty_id__in=ids, attendance_date__range=(start, end),
    )}
    leaves = defaultdict(list)
    for row in LeaveApplication.objects.filter(
        og_code=user.og_code, applicant_id__in=ids, isActive=True, status="APPROVED",
        start_date__lte=end, end_date__gte=start,
    ):
        leaves[row.applicant_id].append((row.start_date, row.end_date))
    holidays = defaultdict(set)
    scope = current_scope()
    for college_id, day in AttendanceHoliday.objects.filter(
        attendance_org(user.og_code), isActive=True, holiday_date__range=(start, end),
    ).values_list("college_id", "holiday_date"):
        holidays[college_id if scope else None].add(day)
    rows = []
    for employee in staff:
        day = max(start, employee.joining_date or start)
        while day <= end:
            punch = punches.get((str(employee.id), day))
            check_in = timezone.localtime(punch.check_in, STAFF_TIME_ZONE).strftime("%H:%M") if punch and punch.check_in else ""
            check_out = timezone.localtime(punch.check_out, STAFF_TIME_ZONE).strftime("%H:%M") if punch and punch.check_out else ""
            if check_in and check_out:
                status = "Present"
            elif check_in:
                status = "Missing check-out"
            elif any(first <= day <= last for first, last in leaves[str(employee.id)]):
                status = "On leave"
            elif day in holidays[employee.college_id if scope else None]:
                status = "Holiday"
            elif day.weekday() >= 5:
                status = "Weekly off"
            else:
                status = "No punch recorded" if day == staff_today() else "Absent"
            rows.append([employee.employee_code, person_name(employee), day, check_in, check_out, punch.total_hours if punch else None, status])
            day += timedelta(days=1)
    return "Employee Attendance Report", ("Employee code", "Employee", "Date", "Check-in", "Check-out", "Hours", "Status"), rows, f"{start.isoformat()} to {end.isoformat()} · local attendance time"


def salary_slip(user, query):
    month = serializers.DateField(input_formats=["%Y-%m"]).run_validation(query.get("month")).replace(day=1)
    admin = is_portal_admin(user)
    employee = user
    if query.get("faculty_id") and admin:
        employee = UserAdmin.objects.filter(pk=serializers.UUIDField().run_validation(query["faculty_id"]),
                                            og_code=user.og_code, isActive=True, role__in=(1, 2, 3, 4, 5)).first()
    if employee is None or employee.role not in (1, 2, 3, 4, 5):
        raise serializers.ValidationError({"msg": "Select a staff member with a saved salary rate."})
    scope = current_scope()
    if scope and employee.college_id:
        with use_scope(CollegeScope(scope.org, employee.college_id, scope.role, scope.actor_id)):
            summary = payroll_summary(employee, month)
    else:
        summary = payroll_summary(employee, month)
    if summary["calculated_amount"] is None:
        raise serializers.ValidationError({"msg": "Payroll needs a salary rate and paid/unpaid settings for approved leave before a slip can be generated."})
    amount = summary["calculated_amount"]
    rate = summary["monthly_amount"]
    processed = len(summary["rows"])
    if not processed:
        raise serializers.ValidationError({"msg": "There are no processed attendance days for this month yet."})
    accrued_base = (rate * processed / summary["month_days"]).quantize(Decimal("0.01"))
    rows = [
        ("Employee", person_name(employee)), ("Employee code", employee.employee_code),
        ("Payroll month", month.strftime("%B %Y")), ("Monthly salary rate (INR)", rate),
        ("Calendar days in month", summary["month_days"]), ("Processed days", processed),
        ("Payable days", summary["paid_days"]), ("Base for processed days (INR)", accrued_base),
        ("Attendance and leave deductions (INR)", accrued_base - amount), ("Calculated pay (INR)", amount),
    ]
    note = "Month-to-date calculation through yesterday." if month.year == staff_today().year and month.month == staff_today().month else ""
    return "Salary Slip", ("Description", "Value"), rows, note


class AcademicReport(PortalView):
    def get(self, request, report):
        user = request.user
        if not isinstance(user, UserAdmin):
            raise PermissionDenied()
        admin = is_portal_admin(user)
        handlers = {"admissions": admissions_report, "syllabus": syllabus_report, "students": student_report,
                    "attendance": attendance_report, "salary": salary_slip}
        if report not in handlers:
            return Response({"msg": "Report not found."}, status=404)
        scope = current_scope()
        if scope and report == "salary" and user.role != 2:
            raise PermissionDenied("Organization Admin access is required.")
        department_report = report in ("syllabus", "attendance", "students") and has_department_menu(user, "/lms/reports")
        personal_legacy_salary = not scope and report == "salary" and user.role == 5
        if not admin and not (department_report or personal_legacy_salary):
            raise PermissionDenied()
        title, headers, rows, note = handlers[report](user, request.query_params)
        if request.query_params.get("export") == "excel":
            return excel_response(title, headers, rows)
        return Response({"n": 1, "data": {"title": title, "headers": headers, "rows": rows, "note": note}})


class UploadSampleWorkbook(PortalView):
    def get(self, request, sample):
        if not isinstance(request.user, UserAdmin):
            raise PermissionDenied()
        if sample == "staff-attendance" and not is_portal_admin(request.user):
            raise PermissionDenied()
        if sample == "lesson-plan":
            return excel_response("Lesson Plan Sample", BulkUploadLessonPlan.required_headers,
                                  [("Intro to Programming", 1, "Introduction", "Basic terminology", 2, None, None, "Demonstration", "", "", "")])
        if sample == "lesson-plan-lectures":
            return excel_response("Lesson Plan Lectures Sample", BulkUploadLessonPlanLectures.required_headers, [])
        if sample == "staff-attendance":
            return excel_response("Staff Attendance Sample", ATTENDANCE_IMPORT_HEADERS, [])
        if sample == "question-bank":
            return excel_response("Question Bank Sample",
                                  ("Course Name", "Subject Name", "Question", "Option 1", "Option 2", "Option 3",
                                   "Option 4", "Correct Option", "Time To Solve", "Marks", "Difficulty Level", "Tags", "Note"), [])
        return Response({"msg": "Sample workbook not found."}, status=404)
