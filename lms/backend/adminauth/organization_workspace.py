from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.response import Response

from adminauth.models import CollegeCourses, UserAdmin
from adminauth.navigation import has_portal_menu
from adminauth.portal import PasswordFields, PortalView, password_error, person_name
from helpers.college_scope import use_scope
from attendance.models import CandidateAttendance, FacultyAttendance, LeaveAdjacentLecture, LeaveApplication
from candidate.models import Candidate
from course.models import Course, FacultyCourseAllocation, LessonPlan, StudyMaterial
from master.models import College, Department, OrganizationCollegeSettings
from reports.academic_workspace import excel_response
from schedule.models import LectureEntry, TimetableSlot, TimetableTemplate, VisitingLecture


class CollegeFields(serializers.ModelSerializer):
    class Meta:
        model = College
        fields = ("id", "college_code", "college_name", "university_name", "affiliation_number", "email", "phone", "address", "status")
        read_only_fields = ("id",)


class OrganizationCollegeOptions(PortalView):
    def get(self, request):
        from .hr import is_org_hr
        if not isinstance(request.user, UserAdmin) or (request.user.role != 2 and not is_org_hr(request.user)):
            raise PermissionDenied("Organization Admin access is required.")
        colleges = College.objects.filter(
            og_code=request.user.og_code, isActive=True, status=True,
        ).order_by("college_name", "id")
        return Response({"n": 1, "data": CollegeFields(colleges, many=True).data})


class OrganizationWorkspace(PortalView):
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not isinstance(request.user, UserAdmin) or request.user.role != 2:
            raise PermissionDenied("Organization Admin access is required.")
        self.org = request.user.og_code
        if not OrganizationCollegeSettings.objects.filter(pk=self.org, enabled=True).exists():
            raise PermissionDenied("The multi-college workspace is not enabled for this organization.")
        dashboard = has_portal_menu(request.user, "/organization/dashboard")
        master = has_portal_menu(request.user, "/organization/colleges")
        if request.method in ("GET", "HEAD") and (dashboard or master):
            return
        if not master:
            raise PermissionDenied("The College Master grant is required.")

    def colleges(self):
        return College.objects.filter(og_code=self.org, isActive=True)

    def get(self, request, college_id=None):
        end = timezone.localdate()
        start = serializers.DateField(default=end - timedelta(days=29)).run_validation(
            request.query_params["from_date"] if "from_date" in request.query_params else serializers.empty
        )
        end = serializers.DateField(default=end).run_validation(
            request.query_params["to_date"] if "to_date" in request.query_params else serializers.empty
        )
        if start > end or (end - start).days > 366:
            raise ValidationError({"msg": "Select a date range of up to 367 days."})
        year = request.query_params.get("academic_year_id")
        year_scope = {}
        if year:
            year_scope = {"academic_year_id": serializers.IntegerField(min_value=1, max_value=2**63 - 1).run_validation(year)}
        colleges = list(self.colleges().order_by("college_name", "id"))
        data = {str(item.id): dict(row, student_count=0, faculty_count=0, lectures=0, plan_count=0, plans_complete=0,
                                  present=0, marked=0, staff_present_days=0, leaves_pending=0, materials=0, guest_lectures=0)
                for item, row in zip(colleges, CollegeFields(colleges, many=True).data)}
        org_fields = {"og_code": self.org, "isActive": True, "college_id__in": data}
        queries = (
            ("student_count", Candidate._base_manager.filter(**org_fields, **year_scope), Q()),
            ("faculty_count", UserAdmin._base_manager.filter(**org_fields, role=5, deactivate=False), Q()),
            ("lectures", LectureEntry._base_manager.filter(**org_fields, **year_scope, lecture_date__range=(start, end)), Q(lecture_status="COMPLETED")),
            ("plan_count", LessonPlan._base_manager.filter(**org_fields, **year_scope), Q()),
            ("plans_complete", LessonPlan._base_manager.filter(**org_fields, **year_scope), Q(status="COMPLETE")),
            ("present", CandidateAttendance._base_manager.filter(**org_fields, **year_scope, attendance_date__range=(start, end)), Q(absent=False)),
            ("marked", CandidateAttendance._base_manager.filter(**org_fields, **year_scope, attendance_date__range=(start, end)), Q(absent=False) | Q(updatedAt__isnull=False)),
            ("staff_present_days", FacultyAttendance._base_manager.filter(**org_fields, attendance_date__range=(start, end)), Q(check_in__isnull=False, check_out__isnull=False)),
            ("leaves_pending", LeaveApplication._base_manager.filter(**org_fields, start_date__lte=end, end_date__gte=start), Q(status__iexact="PENDING")),
            ("materials", StudyMaterial._base_manager.filter(**org_fields, **year_scope), Q(is_published=True)),
        )
        for key, queryset, predicate in queries:
            for row in queryset.order_by().values("college_id").annotate(total=Count("pk", filter=predicate)):
                data[row["college_id"]][key] = row["total"]
        for row in VisitingLecture.objects.filter(
            og_code=self.org, isActive=True, lecture_date__range=(start, end), status__in=("APPROVED", "CONDUCTED"),
        ).order_by().values("host_college_id").annotate(total=Count("pk")):
            if row["host_college_id"] in data:
                data[row["host_college_id"]]["guest_lectures"] = row["total"]
        metric_keys = (
            "student_count", "faculty_count", "lectures", "plan_count", "plans_complete",
            "present", "marked", "staff_present_days", "leaves_pending", "materials", "guest_lectures",
        )
        combined = {key: sum(row[key] for row in data.values()) for key in metric_keys}
        selected = request.query_params.get("college_id")
        if selected and selected not in data:
            raise ValidationError({"msg": "Select a college in this organization."})
        if request.query_params.get("export") == "excel":
            columns = ("college_name", "student_count", "faculty_count", "lectures", "plan_count", "plans_complete",
                       "present", "marked", "staff_present_days", "leaves_pending", "materials", "guest_lectures")
            headers = ("College", "Students", "Faculty", "Lectures", "Lesson plans", "Plans complete",
                       "Student lectures present", "Student lectures marked", "Staff present days", "Pending leave",
                       "Published materials", "Guest lectures")
            rows = [row for row in data.values() if not selected or str(row["id"]) == selected]
            if not selected:
                rows.append({"college_name": "All colleges", **combined})
            return excel_response("College Comparison", headers, ([row[key] for key in columns] for row in rows))
        return Response({"n": 1, "data": list(data.values()), "combined": combined})

    def post(self, request, college_id=None):
        if college_id is not None:
            raise ValidationError({"msg": "Use PATCH to update a college."})
        college = CollegeFields(data=request.data)
        college.is_valid(raise_exception=True)
        college.save(og_code=self.org, createdBy=str(request.user.pk))
        return Response({"n": 1, "msg": "College created.", "data": college.data}, status=201)

    def patch(self, request, college_id=None):
        if college_id is None:
            raise ValidationError({"msg": "Select a college."})
        college = self.colleges().filter(pk=college_id).first()
        if college is None:
            raise NotFound("College not found.")
        fields = CollegeFields(college, data=request.data, partial=True)
        fields.is_valid(raise_exception=True)
        fields.save(updatedBy=str(request.user.pk), updatedAt=timezone.now())
        return Response({"n": 1, "msg": "College updated.", "data": fields.data})


class CollegeAdminFields(PasswordFields):
    name = serializers.CharField(max_length=255)
    email = serializers.EmailField(max_length=254)


class CollegeCourseAssignmentFields(serializers.Serializer):
    course_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1, max_value=2**31 - 1), max_length=2000,
    )


class OrganizationCollegeAssignments(OrganizationWorkspace):
    def course_catalog(self):
        return Course._base_manager.filter(og_code=self.org, isActive=True)

    def get(self, request, college_id):
        college = self.colleges().filter(pk=college_id).first()
        if not college:
            raise NotFound("College not found.")
        code = str(college.id)
        courses = list(self.course_catalog().order_by("course_name", "id").values("id", "course_name"))
        assigned = list(CollegeCourses.objects.filter(
            og_code=self.org, college_id=code, isActive=True, course_id__in=[course["id"] for course in courses],
        ).order_by("id").values("course_id", "department_id"))
        course_departments = {row["course_id"]: row["department_id"] for row in assigned}
        admins = [
            {"id": str(user.id), "name": person_name(user), "email": user.email}
            for user in UserAdmin._base_manager.filter(og_code=self.org, role=3, college_id=code, isActive=True, deactivate=False)
        ]
        names = dict(self.colleges().values_list("pk", "college_name"))
        faculty = []
        for member in UserAdmin._base_manager.filter(
            og_code=self.org, role=5, isActive=True, deactivate=False,
        ).exclude(role_code="ORG_HR").order_by("first_name", "last_name", "id"):
            home = names.get(int(member.college_id)) if (member.college_id or "").isascii() and member.college_id.isdecimal() else None
            name = person_name(member)
            faculty.append({"id": str(member.pk), "name": name, "college_id": member.college_id,
                            "label": f"{name} · {home or 'Unassigned'}"})
        departments = list(Department._base_manager.filter(
            og_code=self.org, college_id=code, isActive=True, status=True,
        ).order_by("department_name").values("id", "department_name"))
        return Response({"n": 1, "data": {"courses": courses, "assigned": list(course_departments), "admins": admins,
                                           "course_departments": course_departments,
                                           "faculty": faculty, "departments": departments}})

    @transaction.atomic
    def post(self, request, college_id):
        college = self.colleges().select_for_update().filter(pk=college_id, status=True).first()
        if not college:
            raise NotFound("College not found.")
        if request.data.get("action") == "assign_faculty":
            return self.assign_faculty(request, college)
        if request.data.get("action") == "assign_course_department":
            return self.assign_course_department(request, college)
        if request.data.get("action") == "create_admin":
            fields = CollegeAdminFields(data=request.data)
            fields.is_valid(raise_exception=True)
            values = fields.validated_data
            email = values["email"].strip().lower()
            if UserAdmin._base_manager.filter(Q(email__iexact=email) | Q(username__iexact=email), isActive=True).exists():
                raise ValidationError({"msg": "An active staff account already uses that sign-in ID."})
            with use_scope(None):
                user = UserAdmin(name=values["name"], email=email, username=email, role=3, user_type=3,
                                 og_code=self.org, college_id=str(college.pk), status=True,
                                 createdBy=str(request.user.pk))
                if error := password_error(values["new_password"], user):
                    raise ValidationError({"msg": error})
                user.set_password(values["new_password"])
                user.save()
            return Response({"n": 1, "msg": "College Admin account created."}, status=201)
        fields = CollegeCourseAssignmentFields(data=request.data)
        if not fields.is_valid():
            raise ValidationError({"msg": "Select valid courses and save the course allotment again."})
        selected = set(fields.validated_data["course_ids"])
        catalog = self.course_catalog()
        if catalog.filter(pk__in=selected).count() != len(selected):
            raise ValidationError({"msg": "One or more courses are no longer in the active catalog. Reload the college and select the courses again."})
        links = CollegeCourses.objects.filter(
            og_code=self.org, college_id=str(college.pk), course_id__in=catalog.values("pk"),
        )
        links.exclude(course_id__in=selected).filter(isActive=True).update(isActive=False, department_id=None)
        existing = {item.course_id for item in links.filter(course_id__in=selected)}
        links.filter(course_id__in=selected).update(isActive=True)
        CollegeCourses.objects.bulk_create([
            CollegeCourses(og_code=self.org, college_id=str(college.pk), course_id=item, createdBy=str(request.user.pk))
            for item in selected - existing
        ])
        return Response({"n": 1, "msg": "College course assignments saved."})

    def destination_department(self, department_id, college):
        if department_id is None:
            return None
        department_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1).run_validation(department_id)
        if not Department._base_manager.filter(
            pk=department_id, og_code=self.org, college_id=str(college.pk), isActive=True, status=True,
        ).exists():
            raise ValidationError({"msg": "Select a department from the destination college."})
        return department_id

    def assign_course_department(self, request, college):
        course_id = serializers.IntegerField(min_value=1, max_value=2**31 - 1).run_validation(request.data.get("course_id"))
        department_id = self.destination_department(request.data.get("department_id"), college)
        count = CollegeCourses.objects.filter(
            og_code=self.org, college_id=str(college.pk), course_id=course_id, isActive=True,
        ).update(department_id=department_id, updatedAt=timezone.now(), updatedBy=str(request.user.pk))
        if not count:
            raise ValidationError({"msg": "Assign this course to the college first."})
        return Response({"n": 1, "msg": "College course department saved."})

    def assign_faculty(self, request, college):
        member_id = serializers.UUIDField().run_validation(request.data.get("faculty_id"))
        member = UserAdmin._base_manager.select_for_update().filter(
            pk=member_id, og_code=self.org, role=5, isActive=True, deactivate=False,
        ).exclude(role_code="ORG_HR").first()
        if not member:
            raise NotFound("Faculty member not found in this organization.")
        target = str(college.pk)
        if member.college_id == target:
            raise ValidationError({"msg": "This faculty member is already mapped to this college."})
        department_id = self.destination_department(request.data.get("department_id"), college)
        today = timezone.localdate()
        staff_id = str(member.pk)
        old = {"og_code": self.org, "college_id": member.college_id, "isActive": True}
        scheduled = TimetableTemplate._base_manager.filter(**old).filter(
            Q(effective_to__isnull=True) | Q(effective_to__gte=today)
        ).values("pk")
        checks = {
            "department head assignments": Department._base_manager.filter(**old, hod_faculty_id=staff_id),
            "staff course allocations": FacultyCourseAllocation._base_manager.filter(**old, faculty_id=staff_id),
            "current timetable slots": TimetableSlot._base_manager.filter(**old, faculty_id=staff_id, timetable_template_id__in=scheduled),
            "pending or upcoming leave": LeaveApplication._base_manager.filter(
                **old, applicant_id=staff_id, end_date__gte=today, status__in=("PENDING", "APPROVED"),
            ),
            "upcoming leave coverage": LeaveAdjacentLecture._base_manager.filter(
                **old, adjacent_faculty_id=staff_id, lecture_date__gte=today,
                status__in=("PENDING", "ACCEPTED", "RESCHEDULED"),
            ),
            "upcoming guest lectures": VisitingLecture.objects.filter(
                og_code=self.org, isActive=True, faculty_id=staff_id, lecture_date__gte=today,
                status__in=("PENDING_HOME", "PENDING_FACULTY", "APPROVED"),
            ),
        }
        linked = [label for label, records in checks.items() if records.exists()]
        if linked:
            raise ValidationError({"msg": "Resolve these assignments before moving the faculty member: " + ", ".join(linked) + "."})
        changes = {"college_id": target, "department_id": department_id,
                   "updatedBy": str(request.user.pk), "updatedAt": timezone.now()}
        if member.faculty_sub_role == "HOD":
            changes["faculty_sub_role"] = "TEACHER"
        with use_scope(None):
            UserAdmin._base_manager.filter(pk=member.pk, og_code=self.org).update(**changes)
        return Response({"n": 1, "msg": "Faculty college assignment saved."})
