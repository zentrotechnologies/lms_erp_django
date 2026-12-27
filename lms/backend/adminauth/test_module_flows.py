from datetime import date, datetime, timezone as utc_timezone
from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile
from urllib.parse import urlencode
from unittest.mock import patch

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from rest_framework.test import APIClient

from adminauth.models import Country, MainRoles, MenuDetails, Permissions, PortalNotification, UserAdmin, UserAdminToken
from attendance.models import AttendanceHoliday, CandidateAttendance, FacultyAttendance, FacultySalaryRate, LeaveApplication, LeaveDesignationChange, LeaveType, LeaveTypeAllotment
from candidate.views import admission_capacity_error
from candidate.models import AdmissionApplication, Candidate, CandidateToken
from course.models import Course, CourseClass, CourseSubjects, FacultyCourseAllocation, LessonPlan, LessonPlanUnit, StudentSubjectAllocation, Subject
from enrollments.models import Enrollments
from master.models import AcademicYear, ClassGroup, Department, Semester
from questionbank.models import Question
from schedule.models import LectureEntry, TimetableSlot
from ticket.models import Ticket
from usermanagement.models import Designation


class ModuleFlowTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = UserAdmin.objects.create_user(
            email="admin@example.test", password="Test-portal-483!", username="admin",
            role=2, user_type=2, og_code="TEST", status=True,
        )
        cls.teacher = UserAdmin.objects.create_user(
            email="teacher@example.test", password="Test-portal-483!", username="teacher",
            role=5, user_type=5, faculty_sub_role="TEACHER", og_code="TEST", status=True,
        )
        cls.student = Candidate.objects.create_user(
            email="student@example.test", password="Test-portal-483!", username="student",
            first_name="Student", og_code="TEST",
        )
        cls.year = AcademicYear.objects.create(
            academic_year_name="2026-27", start_date="2026-06-01", end_date="2027-05-31", og_code="TEST",
        )
        cls.semester = Semester.objects.create(semester_name="Semester 1", semester_number=1)
        cls.group = ClassGroup.objects.create(class_name="First year", semester_ids=[cls.semester.id], og_code="TEST")
        cls.course = Course.objects.create(course_name="Computer Science", og_code="TEST")
        cls.subject = Subject.objects.create(subject_name="Programming", subject_code="CS1", og_code="TEST")
        cls.scope = {
            "academic_year_id": cls.year.id, "course_id": cls.course.id,
            "class_id": cls.group.id, "semester_id": cls.semester.id,
        }
        CourseClass.objects.create(course_id=cls.course.id, class_id=cls.group.id, og_code="TEST")
        StudentSubjectAllocation.objects.create(**cls.scope, subject_id=cls.subject.id, student_id=str(cls.student.id), og_code="TEST")

    def setUp(self):
        self.client = self.as_user(self.admin)

    def as_user(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def post(self, module, route, data=None, *, client=None, status=200, format="json"):
        response = (client or self.client).post(f"/api/{module}/{route}", data or {}, format=format)
        self.assertEqual(response.status_code, status, response.data)
        return response.json()

    def get(self, module, route, *, client=None, status=200):
        response = (client or self.client).get(f"/api/{module}/{route}")
        self.assertEqual(response.status_code, status, response.data)
        return response.json()

    def test_bulk_student_promotion_keeps_login_and_academic_history(self):
        source = self.scope
        for field, value in {
            "academic_year_id": self.year.pk, "class_group_id": self.group.pk,
            "semester_id": self.semester.pk, "course_id": self.course.pk,
        }.items():
            setattr(self.student, field, str(value))
        self.student.admission_status = "Approved"
        self.student.save()
        other = Candidate.objects.create_user(
            email="second@example.test", password="Test-portal-483!", first_name="Second",
            og_code="TEST", academic_year_id=str(self.year.pk), class_group_id=str(self.group.pk),
            semester_id=str(self.semester.pk), course_id=str(self.course.pk), admission_status="Confirmed",
        )
        application = AdmissionApplication.objects.create(
            candidate_id=str(self.student.pk), academic_year_id=self.year.pk,
            class_group_id=self.group.pk, course_id=self.course.pk, og_code="TEST",
        )
        punch = CandidateAttendance.objects.create(
            candidate_id=str(self.student.pk), academic_year_id=str(self.year.pk), subject_id=str(self.subject.pk),
            course_id=str(self.course.pk), og_code="TEST", absent=False,
            attendance_date=date(2026, 8, 1), class_id=str(self.group.pk), semester_id=str(self.semester.pk),
        )
        second_year = AcademicYear.objects.create(
            academic_year_name="2027-28", start_date=date(2027, 6, 1), end_date=date(2028, 5, 31), og_code="TEST",
        )
        second_semester = Semester.objects.create(semester_number=2, semester_name="Semester 2")
        group = ClassGroup.objects.create(class_name="Second year", division="A", semester_ids=[second_semester.pk], og_code="TEST")
        mapping = CourseClass.objects.create(course_id=self.course.pk, class_id=group.pk, max_enrollment=2, og_code="TEST")
        scope = {
            "course_id": self.course.pk, "source_year": self.year.pk, "source_class": self.group.pk,
            "target_year": second_year.pk, "target_class": group.pk, "target_semester": second_semester.pk,
        }
        route = "student-promotion"
        self.get("candidate", route, client=self.as_user(self.teacher), status=403)
        self.assertEqual(len(self.get("candidate", route)["data"]["courses"]), 1)
        self.assertEqual(len(self.post("candidate", route, scope)["data"]["students"]), 2)
        self.assertFalse(Enrollments.objects.filter(candidate=str(self.student.pk)).exists())
        selected = {**scope, "student_ids": [str(self.student.pk), str(other.pk)]}
        preview = self.post("candidate", route, selected)["data"]["preview_token"]
        mapping.max_enrollment = 1
        mapping.save()
        self.post("candidate", route, {"preview_token": preview}, status=400)
        self.student.refresh_from_db()
        self.assertEqual(self.student.academic_year_id, str(source["academic_year_id"]))
        self.assertEqual(Enrollments.objects.filter(og_code="TEST").count(), 0)
        mapping.max_enrollment = 2
        mapping.save()
        self.assertEqual(self.post("candidate", route, {"preview_token": preview})["data"]["promoted"], 2)
        self.post("candidate", route, {"preview_token": preview}, status=400)
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password("Test-portal-483!"))
        self.assertEqual(self.student.email, "student@example.test")
        self.assertEqual(self.student.academic_year_id, str(second_year.pk))
        self.assertEqual(self.student.class_group_id, str(group.pk))
        self.assertEqual(self.student.semester_id, str(second_semester.pk))
        self.assertEqual(Enrollments.objects.filter(candidate=str(self.student.pk)).count(), 2)
        old = Enrollments.objects.get(candidate=str(self.student.pk), academic_year_id=self.year.pk)
        self.assertEqual(old.semester_id, self.semester.pk)
        self.assertEqual(old.application_id, str(application.pk))
        self.assertEqual(Enrollments.objects.get(candidate=str(self.student.pk), academic_year_id=second_year.pk).semester_id, second_semester.pk)
        self.assertEqual(self.post("candidate", "update-admission", {"id": application.pk, "semester_id": self.semester.pk})["n"], 0)
        self.assertEqual(self.post("candidate", "delete-admission", {"id": application.pk})["n"], 0)
        application.refresh_from_db()
        punch.refresh_from_db()
        self.assertTrue(application.isActive)
        self.assertEqual(punch.academic_year_id, str(self.year.pk))
        self.assertTrue(StudentSubjectAllocation.objects.filter(student_id=str(self.student.pk), academic_year_id=self.year.pk).exists())

        target = {"academic_year_id": second_year.id, "course_id": self.course.id,
                  "class_id": group.id, "semester_id": second_semester.id}
        roster = self.post("candidate", "get-course-student-list", target)["data"]
        self.assertEqual({row["id"] for row in roster}, {str(self.student.pk), str(other.pk)})
        CourseSubjects.objects.create(course_id=self.course.id, class_id=group.id, semester_no=second_semester.id,
                                      subject_id=self.subject.id, og_code="TEST")
        allocation = {**target, "subject_ids": [self.subject.id], "student_ids": [str(self.student.pk)]}
        other_group = ClassGroup.objects.create(class_name="Second year", division="B", semester_ids=[second_semester.pk], og_code="TEST")
        CourseClass.objects.create(course_id=self.course.id, class_id=other_group.id, og_code="TEST")
        CourseSubjects.objects.create(course_id=self.course.id, class_id=other_group.id, semester_no=second_semester.id,
                                      subject_id=self.subject.id, og_code="TEST")
        wrong_class = self.post("course", "allocate-subjects-to-student", {**allocation, "class_id": other_group.id})
        self.assertEqual(wrong_class["n"], 0)
        self.assertFalse(StudentSubjectAllocation.objects.filter(student_id=str(self.student.pk), academic_year_id=second_year.id).exists())
        self.assertEqual(self.post("course", "allocate-subjects-to-student", allocation)["n"], 1)
        self.assertTrue(StudentSubjectAllocation.objects.filter(student_id=str(self.student.pk), academic_year_id=second_year.id).exists())

    def test_role_login_and_self_profile(self):
        MainRoles.objects.bulk_create([MainRoles(id=1, name="Admin"), MainRoles(id=6, name="Student")])
        payload = {"username": "student", "password": "Test-portal-483!", "role": 1}
        client = APIClient()
        self.assertEqual(self.post("adminauth", "login", payload, client=client)["n"], 0)
        login = self.post("adminauth", "login", {**payload, "role": 6}, client=client)
        self.assertEqual(login["data"]["role"], 6)
        client.credentials(HTTP_AUTHORIZATION="Bearer " + login["token"])
        profile = self.get("adminauth", "my-profile", client=client)["data"]
        self.assertEqual(profile["email"], self.student.email)
        self.assertNotIn("password", profile)

    def test_permission_changes_update_the_users_menu(self):
        admin_role = Designation.objects.create(role_code="ADMIN_PORTAL", role_name="Portal admin", og_code="TEST")
        student_role = Designation.objects.create(role_code="STUDENT_PORTAL", role_name="Student", og_code="TEST")
        root = MenuDetails.objects.create(menu_name="Learning", parent_id=555, sort_order=1)
        library = MenuDetails.objects.create(menu_name="Library", menu_path="/LMS/material-library", parent_id=root.pk, sort_order=2)
        permissions = MenuDetails.objects.create(menu_name="Permissions", menu_path="/user-management/permissions")
        Permissions.objects.create(role_id=admin_role.id, menu_id=permissions.id)
        student = self.as_user(self.student)
        self.assertEqual(self.get("adminauth", "my-menu", client=student)["data"], [])
        grants = {"role_id": student_role.id, "menu_id": [library.id]}
        self.post("adminauth", "add-permission", grants, client=self.as_user(self.teacher), status=403)
        self.assertEqual(self.post("adminauth", "add-permission", grants)["n"], 1)
        self.assertEqual([row["menu_name"] for row in self.get("adminauth", "my-menu", client=student)["data"]], ["Learning", "Library"])
        self.assertEqual(self.post("adminauth", "add-permission", {**grants, "menu_id": []})["n"], 1)
        self.assertEqual(self.get("adminauth", "my-menu", client=student)["data"], [])

    def test_admission_password_setup_and_admin_reset(self):
        MainRoles.objects.create(id=6, name="Student")
        payload = {
            "first_name": "Sample", "email": "new-student@example.test", "mobilenumber": "9765401234",
            "academic_year_id": self.year.pk, "course_id": self.course.pk,
            "class_group_id": self.group.pk, "semester_id": self.semester.pk,
        }
        password = "Mango!Orbit-7248"
        forbidden = self.post("candidate", "add-admission", {**payload, "password": password},
                              client=self.as_user(self.teacher), status=403)
        self.assertEqual(forbidden["n"], 0)
        self.assertEqual(self.post("candidate", "add-admission", {**payload, "password": "123"})["n"], 0)
        configured = self.post("candidate", "add-admission", {**payload, "password": password})
        self.assertEqual(configured["n"], 1, configured)
        self.assertNotIn("password", configured["data"])
        student = Candidate.objects.get(email=payload["email"])
        self.assertTrue(student.check_password(password))
        self.assertTrue(student.must_change_password)
        fallback_payload = {**payload, "email": "starter@example.test", "mobilenumber": "9876509876"}
        starter = self.post("candidate", "add-admission", fallback_payload)
        self.assertEqual(starter["n"], 1, starter)
        self.assertTrue(Candidate.objects.get(email=fallback_payload["email"]).check_password(fallback_payload["mobilenumber"][-6:]))

        client = APIClient()
        credentials = {"username": student.email, "role": 6, "password": password}
        login = self.post("adminauth", "login", credentials, client=client)
        self.assertTrue(login["data"]["must_change_password"])
        self.assertEqual(login["menuItems"], [])
        client.credentials(HTTP_AUTHORIZATION="Bearer " + login["token"])
        blocked = self.get("adminauth", "my-profile", client=client, status=403)
        self.assertEqual(blocked["code"], "password_change_required")
        self.get("attendance", "student-attendance", client=client, status=403)
        self.get("adminauth", "my-menu", client=client, status=403)
        chosen = "Flamingo!Brook-9185"
        change = {"current_password": password, "new_password": chosen}
        self.post("adminauth", "change-password", {**change, "current_password": "incorrect"}, client=client, status=400)
        self.post("adminauth", "change-password", change, client=client)
        self.get("adminauth", "my-profile", client=client, status=401)
        client.credentials()
        credentials["password"] = chosen
        login = self.post("adminauth", "login", credentials, client=client)
        self.assertFalse(login["data"]["must_change_password"])
        client.credentials(HTTP_AUTHORIZATION="Bearer " + login["token"])
        self.get("adminauth", "my-profile", client=client)
        reset = f"admissions/{configured['data']['application_id']}/reset-password"
        replacement = {"new_password": "Harbor!Juniper-8349"}
        self.post("candidate", reset, replacement, client=client, status=403)
        self.post("candidate", reset, replacement, client=self.as_user(self.teacher), status=403)
        with patch.object(self.admin, "og_code", "OTHER"):
            self.post("candidate", reset, replacement, status=404)
        self.post("candidate", reset, {"new_password": chosen}, status=400)
        self.post("candidate", reset, replacement)
        self.assertFalse(CandidateToken.objects.filter(user_id=str(student.pk), isActive=True).exists())
        client.credentials()
        self.assertEqual(self.post("adminauth", "login", credentials, client=client)["n"], 0)
        credentials["password"] = replacement["new_password"]
        login = self.post("adminauth", "login", credentials, client=client)
        self.assertTrue(login["data"]["must_change_password"])
        client.credentials(HTTP_AUTHORIZATION="Bearer " + login["token"])
        self.get("adminauth", "my-profile", client=client, status=403)
        self.post("adminauth", "change-password", {
            "current_password": replacement["new_password"], "new_password": "Pineapple!Orbit-5196",
        }, client=client)
        student.refresh_from_db()
        self.assertFalse(student.must_change_password)

    def test_password_reset_is_single_use(self):
        client = APIClient()
        response = self.post("adminauth", "request-password-reset", {"email": self.student.email, "role": "student"}, client=client)
        self.assertEqual(response["n"], 1)
        code = mail.outbox[-1].body.split("Reset code: ", 1)[1].splitlines()[0]
        form = {"code": code, "new_password": "Reset-portal-634!"}
        self.assertEqual(self.post("adminauth", "confirm-password-reset", form, client=client)["n"], 1)
        self.post("adminauth", "confirm-password-reset", form, client=client, status=400)
        self.student.refresh_from_db()
        self.assertTrue(self.student.check_password(form["new_password"]))

    def test_notification_inbox_is_private_and_can_page_and_mark_read(self):
        teacher = self.as_user(self.teacher)
        student = self.as_user(self.student)
        staff = {"og_code": "TEST", "recipient_id": self.teacher.pk, "recipient_kind": "staff",
                 "destination": "leave", "title": "Lecture cover requested", "message": "New request."}
        PortalNotification.objects.bulk_create([PortalNotification(**staff) for _ in range(21)])
        other = PortalNotification.objects.create(**{**staff, "recipient_id": self.admin.pk})
        PortalNotification.objects.create(**{**staff, "recipient_kind": "student"})
        PortalNotification.objects.create(**{**staff, "og_code": "OTHER"})
        self.assertEqual(self.get("adminauth", "notifications?summary=1", client=teacher), {"unread_count": 21})
        page = self.get("adminauth", "notifications", client=teacher)
        self.assertEqual(len(page["data"]), 20)
        older = self.get("adminauth", f"notifications?before={page['next_before']}", client=teacher)
        self.assertEqual(len(older["data"]), 1)
        self.assertIsNone(older["next_before"])
        self.assertEqual(self.get("adminauth", "notifications", client=student)["data"], [])
        self.post("adminauth", "notifications", {"id": other.pk}, client=teacher, status=404)
        first = {"id": page["data"][0]["id"]}
        self.assertEqual(self.post("adminauth", "notifications", first, client=teacher)["unread_count"], 20)
        self.assertEqual(self.post("adminauth", "notifications", first, client=teacher)["unread_count"], 20)
        self.assertEqual(self.post("adminauth", "notifications", {"all": True}, client=teacher)["unread_count"], 0)
        self.assertEqual(self.get("adminauth", "notifications?summary=1")["unread_count"], 1)
        self.post("adminauth", "notifications", {"all": True, **first}, client=teacher, status=400)

    def test_priority_modules_validate_payload_and_record_ids(self):
        endpoint = "/api/attendance/leave-list"
        response = self.client.post(endpoint, ["PENDING"], format="json")
        self.assertEqual(response.status_code, 400, response.data)
        cases = (
            ("attendance", "leave-details", "id"),
            ("attendance", "update-leave-type", "id"),
            ("attendance", "delete-leave-type", "id"),
            ("attendance", "add-leave-allotment", "leave_type_id"),
            ("attendance", "update-leave-allotment", "id"),
            ("attendance", "delete-leave-allotment", "id"),
            ("course", "get-lesson-plan-details", "lesson_plan_id"),
            ("course", "delete-lesson-plan", "lesson_plan_id"),
            ("master", "delete-academicyear", "id"),
            ("master", "delete-classgroup", "id"),
            ("master", "delete-department", "id"),
        )
        for module, endpoint, field in cases:
            for invalid in ("invalid", True, "9223372036854775808"):
                with self.subTest(endpoint=endpoint, invalid=invalid):
                    payload = {"designation_id": 1, "academic_year_id": 1, field: invalid}
                    self.assertEqual(self.post(module, endpoint, payload)["n"], 0)

    def test_student_attendance_uses_the_campus_date_near_midnight(self):
        student = self.as_user(self.student)
        india_midnight = datetime(2026, 12, 11, 19, 0, tzinfo=utc_timezone.utc)
        with patch("django.utils.timezone.now", return_value=india_midnight):
            report = self.get("attendance", "student-attendance?from_date=2026-12-12&to_date=2026-12-12", client=student)
            self.assertEqual(report["data"]["to_date"], "2026-12-12")
            self.get("attendance", "student-attendance?from_date=2026-12-13&to_date=2026-12-13", client=student, status=400)

    def test_timetable_to_attendance_and_published_material(self):
        teacher = self.as_user(self.teacher)
        student = self.as_user(self.student)
        plan = LessonPlan.objects.create(
            **self.scope, subject_id=self.subject.id, title="Programming", prepared_by=str(self.teacher.id), og_code="TEST",
        )
        unit = LessonPlanUnit.objects.create(lesson_plan_id=plan.id, unit_title="Arrays", unit_number=1,
            planned_lectures=2, planned_start_date="2026-12-20", og_code="TEST")
        FacultyCourseAllocation.objects.create(
            academic_year_id=self.year.id, course_id=self.course.id, semester_id=self.semester.id,
            subject_id=self.subject.id, faculty_id=str(self.teacher.id), og_code="TEST",
        )
        source = {**self.scope, "class_group_id": self.group.id, "template_name": "Thursday timetable",
                  "days": [3], "periods_per_day": 1}
        broken = self.post("schedule", "add-template", {**source, "days": [8]})
        self.assertEqual(broken["n"], 0)
        template = self.post("schedule", "add-template", source)
        self.assertEqual(template["data"]["slots_count"], 1, template)
        slot_id = template["data"]["slots"][0]["id"]
        result = self.post("schedule", "slot-edit", {"slot_id": slot_id, "subject_id": self.subject.id, "faculty_id": str(self.teacher.id)})
        self.assertEqual(result["n"], 1, result)
        timetable_url = "my-timetable?date=2026-12-10"
        self.assertEqual(self.get("schedule", timetable_url, client=teacher)["data"][0]["timetable_slot_id"], slot_id)
        self.assertEqual(self.get("schedule", timetable_url, client=student)["data"], [])
        self.student.academic_year_id = str(self.year.id)
        self.student.course_id = str(self.course.id)
        self.student.class_group_id = str(self.group.id)
        self.student.semester_id = str(self.semester.id)
        self.student.save()
        student_slots = self.get("schedule", timetable_url, client=student)["data"]
        self.assertEqual([row["timetable_slot_id"] for row in student_slots], [slot_id])
        self.assertEqual(student_slots[0]["lecturer"], "teacher")
        self.get("schedule", timetable_url, status=403)
        lecture = {**self.scope, "lecture_date": "2026-12-10", "timetable_slot_id": slot_id,
                   "subject_id": self.subject.id, "teaching_method": "Demonstration",
                   "lesson_plan_units": [{"unit_id": unit.id, "status": "INCOMPLETE", "lecture_count": "1.0"}]}
        available = self.post("course", "get-lesson-plan-units-for-the-day", {**self.scope, "date": lecture["lecture_date"], "subject_id": self.subject.id}, client=teacher)
        self.assertEqual([row["id"] for row in available["data"]], [unit.id])
        self.assertEqual(self.post("schedule", "save-new-lecture-entry", lecture, client=teacher)["n"], 1)
        self.assertEqual(self.post("schedule", "save-new-lecture-entry", lecture, client=teacher)["n"], 0)
        attendance = {"attendance_date": lecture["lecture_date"], "timetable_slot_id": slot_id,
                      "candidate_id": str(self.student.id), "attendance_status": "PRESENT"}
        invalid = self.post("attendance", "mark-candidate-attendance", {
            **attendance, "candidate_ids": [str(self.student.id), "not-on-roster"],
        }, client=teacher)
        self.assertEqual(invalid["n"], 0)
        self.assertTrue(CandidateAttendance.objects.get(candidate_id=self.student.id).absent)
        report_url = "student-attendance?from_date=2026-12-10&to_date=2026-12-10"
        with patch("attendance.student_workspace.staff_today", return_value=date(2026, 12, 10)):
            self.assertEqual(self.get("attendance", report_url, client=student)["data"]["marked"], 0)
        self.get("attendance", report_url, client=teacher, status=403)
        marked = self.post("attendance", "mark-candidate-attendance", {
            **attendance, "candidate_ids": [str(self.student.id), str(self.student.id)],
        }, client=teacher)
        self.assertEqual(len(marked["data"]), 1)
        with patch("attendance.student_workspace.staff_today", return_value=date(2026, 12, 10)):
            report = self.get("attendance", report_url, client=student)["data"]
        self.assertEqual((report["marked"], report["present"], report["percentage"]), (1, 1, 100))
        self.assertEqual(report["subjects"][0]["code"], self.subject.subject_code)
        saved = LectureEntry.objects.get(timetable_slot_id=slot_id)
        roster = self.post("schedule", "get-students-list-for-the-lecture", {"register_scope": "college", "lecture_entry_id": saved.id})
        self.assertEqual(roster["data"][0]["attendance_percentage"], 100)
        material = {"lecture_entry_id": saved.id, "lesson_plan_unit_id": unit.id,
                    "title": "Arrays recap", "material_type": "TEXT", "material_text": "Practise indexing."}
        upload = self.post("course", "upload-study-material", material, client=teacher, format="multipart")
        self.assertEqual(upload["n"], 1, upload)
        self.assertEqual(self.get("course", "study-material-library", client=student)["count"], 0)
        self.assertEqual(self.get("adminauth", "notifications", client=student)["unread_count"], 0)
        unassigned = Candidate.objects.create_user(email="unassigned-material@example.test", og_code="TEST")
        publication = f"study-material-library/{upload['data']['id']}/publication"
        self.post("course", publication, {"published": True})
        self.post("course", publication, {"published": True})
        notices = self.get("adminauth", "notifications", client=student)
        self.assertEqual([row["destination"] for row in notices["data"]], ["materials"])
        self.assertEqual(self.get("adminauth", "notifications", client=self.as_user(unassigned))["data"], [])
        materials = self.get("course", f"study-material-library?lecture_entry_id={saved.id}&material_type=TEXT&options=1", client=student)
        self.assertEqual(materials["data"][0]["title"], "Arrays recap")
        self.assertEqual(materials["options"]["subject_id"][0]["label"], "CS1 · Programming")
        self.assertEqual(self.get("course", f"study-material-library?lecture_entry_id={saved.id}&material_type=FILE", client=student)["count"], 0)
        register = self.post("schedule", "executed-lecture-entry-list", {"register_scope": "college"})
        self.assertEqual(register["data"][0]["material_count"], 1)
        with patch("adminauth.dashboard.timezone.localdate", return_value=date(2026, 12, 10)):
            stats = self.get("adminauth", "dashboard-statistics?weeks=4", client=student)["data"]
        self.assertEqual(stats["attendance"], {"present": 1, "absent": 0, "marked": 1})

    def test_timetable_rejects_invalid_dates_and_unrepresentable_weeks(self):
        teacher = self.as_user(self.teacher)
        for value in ("2026-02-30", "2026-13-01", "9999-12-31"):
            with self.subTest(value=value):
                self.get("schedule", "my-timetable?date=" + value, status=400, client=teacher)

    def test_holiday_validation_and_calendar(self):
        self.assertEqual(self.post("attendance", "add-holiday", {"holiday_date": "bad", "name": "Festival"})["n"], 0)
        holiday = self.post("attendance", "add-holiday", {"holiday_date": "2026-12-25", "name": "Festival"})
        self.assertEqual(holiday["n"], 1)
        student = self.as_user(self.student)
        self.assertEqual(self.post("attendance", "holiday-list", client=student)["data"][0]["name"], "Festival")
        self.assertEqual(self.post("attendance", "delete-holiday", {"id": holiday["data"]["id"]})["n"], 1)
        self.assertEqual(self.post("attendance", "holiday-list", client=student)["data"], [])

    def test_master_years_and_designation_validation(self):
        self.assertEqual(self.post("master", "academic-year-list", {"is_active": "active"})["data"][0]["id"], self.year.id)
        data = {"role_code": "REVIEWER", "role_name": "Reviewer"}
        self.assertEqual(self.post("usermanagement", "add-designation", {})["n"], 0)
        self.assertEqual(self.post("usermanagement", "add-designation", data)["n"], 1)
        self.assertEqual(self.post("usermanagement", "add-designation", data)["n"], 0)

    def test_student_allocation_roster_reflects_subject_removal(self):
        AdmissionApplication.objects.create(
            candidate_id=str(self.student.id), og_code="TEST", academic_year_id=str(self.year.id),
            course_id=str(self.course.id), class_group_id=str(self.group.id),
        )
        self.assertEqual(self.post("candidate", "get-course-student-list")["n"], 0)
        self.assertEqual(self.post("candidate", "get-course-student-list", {**self.scope, "semester_id": "invalid"})["n"], 0)
        before = self.post("candidate", "get-course-student-list", self.scope)["data"][0]
        self.assertEqual(before["subject_count"], 1)
        self.assertNotIn("password", before)
        removal = {**self.scope, "student_id": str(self.student.id), "subject_id": self.subject.id}
        self.assertEqual(self.post("course", "remove-subject-from-student", removal)["n"], 1)
        after = self.post("candidate", "get-course-student-list", self.scope)["data"][0]
        self.assertEqual(after["subject_count"], 0)
        self.assertEqual(after["class_name"], "First year")
        self.assertIsNone(after["attendance_percentage"])

    def test_faculty_allocation_removal_is_scoped_to_the_selected_semester(self):
        second = Semester.objects.create(semester_name="Semester 2", semester_number=2)
        for semester_id in (self.semester.id, second.id):
            CourseSubjects.objects.create(
                course_id=self.course.id, subject_id=self.subject.id, semester_no=semester_id, og_code="TEST",
            )
        assignment = {"academic_year_id": self.year.id, "course_id": self.course.id, "faculty_id": str(self.teacher.id)}
        for semester_id in (self.semester.id, second.id):
            result = self.post("course", "allocate-subjects-to-faculty", {
                **assignment, "semester_id": semester_id, "subject_ids": [self.subject.id],
            })
            self.assertEqual(result["n"], 1, result)
        self.assertEqual(self.post("course", "allocate-subjects-to-faculty", {
            **assignment, "semester_id": self.semester.id, "subject_ids": [],
        })["n"], 1)
        first = self.post("course", "get-allocated-subjects-of-faculty", {**assignment, "semester_id": self.semester.id})
        remaining = self.post("course", "get-allocated-subjects-of-faculty", {**assignment, "semester_id": second.id})
        self.assertEqual(first["data"], [])
        self.assertEqual([row["id"] for row in remaining["data"]], [self.subject.id])

    def test_feedback_category_create_list_and_duplicate_validation(self):
        self.assertEqual(self.post("feedback", "add-feedback-category")["n"], 0)
        self.assertEqual(self.post("feedback", "add-feedback-category", {"name": "Teaching"})["n"], 1)
        self.assertEqual(self.post("feedback", "add-feedback-category", {"name": "teaching"})["n"], 0)
        self.assertEqual(self.get("feedback", "feedback-category-list")["data"][0]["name"], "Teaching")

    def test_exam_matching_validates_totals(self):
        Question.objects.create(course_id=self.course.id, og_code="TEST", difficulty_level="Easy",
            time_to_solve=30, marks=2, question_text="Arrays")
        endpoint = "find-number-of-exam-question"
        self.assertEqual(self.post("exam", endpoint)["n"], 0)
        data = {"course": self.course.id, "total_marks": 2, "time_to_solve": 30, "difficulty_level": "Easy"}
        self.assertEqual(self.post("exam", endpoint, data)["length"], 1)
        self.assertEqual(self.post("exam", endpoint, {**data, "time_to_solve": 31})["n"], 0)

    def test_enrollment_lookup_filters_by_status(self):
        Enrollments.objects.create(candidate=str(self.student.id), course=str(self.course.id), schedule="0",
            enrollments_status="3", college_id=str(self.admin.id), og_code="TEST")
        declined = self.post("enrollments", "enrollments-list", {"enrollments_status": "enrolldeclined"})
        self.assertEqual(declined["data"][0]["course_name"], self.course.course_name)
        self.assertEqual(self.post("enrollments", "enrollments-list", {"enrollments_status": "approved"})["data"], [])

    def test_rules_only_lists_eligible_countries(self):
        eligible = Country.objects.create(name="Eligible", phonecode="1", is_eligibile=True)
        hidden = Country.objects.create(name="Hidden", phonecode="2", is_eligibile=False)
        self.assertEqual(self.post("rules", "get-country-rule-form-details", {"country_id": hidden.pk})["n"], 0)
        details = self.post("rules", "get-country-rule-form-details", {"country_id": eligible.pk})
        self.assertEqual(details["data"]["name"], "Eligible")

    def test_ticket_status_and_assignment_counts(self):
        pending = Ticket.objects.create(subject="Pending case", status="Pending", og_code="TEST")
        Ticket.objects.create(subject="Open case", status="Open", og_code="TEST")
        Ticket.objects.create(subject="Other college", status="Open", og_code="OTHER")
        self.assertEqual(self.post("ticket", "assign-user-to-ticket", {"ticket": pending.id})["n"], 0)
        assignment = {"ticket": pending.id, "userid": str(self.teacher.id)}
        self.assertEqual(self.post("ticket", "assign-user-to-ticket", assignment)["n"], 1)
        self.assertEqual(self.post("ticket", "assign-user-to-ticket", assignment)["n"], 0)
        self.assertEqual(self.post("ticket", "get-ticket-counts-api", {"enddate": "bad"})["n"], 0)
        counts = self.post("ticket", "get-ticket-counts-api")["data"]
        self.assertEqual((counts["allticket"], counts["openticket"], counts["pendingticket"], counts["unassignedticket"]), (2, 1, 1, 1))

    def test_admissions_report_uses_reviewed_status_and_rejects_invalid_scope(self):
        self.student.admission_status = "Approved"
        self.student.save(update_fields=["admission_status"])
        AdmissionApplication.objects.create(
            candidate_id=str(self.student.id), og_code="TEST", academic_year_id=str(self.year.id),
            course_id=str(self.course.id), class_group_id=str(self.group.id),
        )
        route = "academic/admissions"
        self.get("reports", route, client=self.as_user(self.teacher), status=403)
        self.get("reports", route + "?course_id=abc", status=400)
        rows = self.get("reports", route)["data"]["rows"]
        self.assertEqual(rows[0][6], "Approved")

    def test_profile_only_resolves_department_in_the_employees_organization(self):
        department = Department.objects.create(og_code="TEST", department_name="Computer Science")
        unrelated = Department.objects.create(og_code="OTHER", department_name="Other college")
        self.teacher.department_id = department.pk
        self.teacher.work_group = "Group II"
        self.teacher.joining_date = date(2022, 3, 15)
        self.teacher.save(update_fields=["department_id", "work_group", "joining_date"])
        client = self.as_user(self.teacher)
        profile = self.get("adminauth", "my-profile", client=client)["data"]
        self.assertEqual((profile["department"], profile["work_group"], profile["joining_date"]),
                         ("Computer Science", "Group II", "2022-03-15"))
        self.teacher.department_id = unrelated.pk
        self.teacher.save(update_fields=["department_id"])
        self.assertIsNone(self.get("adminauth", "my-profile", client=client)["data"]["department"])
        student = self.get("adminauth", "my-profile", client=self.as_user(self.student))["data"]
        self.assertNotIn("employment_type", student)

    def test_report_calculates_active_and_inactive_colleges(self):
        UserAdmin.objects.create(name="Main college", user_type=3, is_parent_college=True, status=True, og_code="TEST")
        UserAdmin.objects.create(name="Closed college", user_type=4, status=False, og_code="TEST")
        counts = self.post("reports", "get-college-report-counts-api")["data"]
        self.assertEqual((counts["total_active_colleges"], counts["total_inactive_colleges"]), (1, 1))


    def test_faculty_allocation_status_and_class_exclusivity(self):
        second = UserAdmin.objects.create_user(email="second@example.test", role=5, user_type=5, og_code="TEST")
        other = ClassGroup.objects.create(class_name="Second division", semester_ids=[self.semester.id], og_code="TEST")
        CourseClass.objects.create(course_id=self.course.id, class_id=other.id, og_code="TEST")
        CourseSubjects.objects.create(course_id=self.course.id, subject_id=self.subject.id, semester_no=self.semester.id, og_code="TEST")
        route = "allocate-subjects-to-faculty"
        status = self.post("course", "faculty-subject-allocation-status", self.scope)
        self.assertEqual(status["data"][0]["faculty_ids"], [])
        assignment = {**self.scope, "faculty_id": str(self.teacher.id), "subject_ids": [self.subject.id]}
        self.assertEqual(self.post("course", route, assignment)["n"], 1)
        self.assertEqual(self.post("course", route, {**assignment, "faculty_id": str(second.id)})["n"], 0)
        self.assertEqual(self.post("course", route, {**assignment, "faculty_id": str(second.id), "class_id": other.id})["n"], 1)
        self.assertEqual(self.post("course", "faculty-subject-allocation-status", self.scope)["data"][0]["faculty_ids"], [str(self.teacher.id)])
        self.assertEqual(self.post("course", route, {**assignment, "subject_ids": []})["n"], 1)
        self.assertEqual(self.post("course", "faculty-subject-allocation-status", self.scope)["data"][0]["faculty_ids"], [])

    def test_bulk_student_allocation_preserves_prior_subjects_and_validates_class(self):
        AdmissionApplication.objects.create(candidate_id=str(self.student.id), og_code="TEST",
            academic_year_id=self.year.id, course_id=self.course.id, class_group_id=self.group.id)
        elective = Subject.objects.create(subject_name="Elective", subject_code="E1", og_code="TEST")
        other_class = ClassGroup.objects.create(class_name="Another division", semester_ids=[self.semester.id], og_code="TEST")
        CourseSubjects.objects.create(course_id=self.course.id, class_id=self.group.id, semester_no=self.semester.id,
            subject_id=elective.id, og_code="TEST")
        listed = self.post("course", "subject-list-by-course-and-semester", self.scope)
        self.assertEqual([item["id"] for item in listed["data"]], [elective.id])
        payload = {**self.scope, "student_ids": [str(self.student.id)], "subject_ids": [elective.id]}
        self.assertEqual(self.post("course", "allocate-subjects-to-student", {**payload, "class_id": other_class.id})["n"], 0)
        self.assertEqual(self.post("course", "allocate-subjects-to-student", payload)["n"], 1)
        self.assertEqual(self.post("course", "allocate-subjects-to-student", payload)["n"], 1)
        self.assertSetEqual(set(StudentSubjectAllocation.objects.filter(isActive=True).values_list("subject_id", flat=True)),
            {elective.id, self.subject.id})
        self.assertEqual(StudentSubjectAllocation.objects.filter(isActive=True).count(), 2)

    def test_batch_count_splits_evenly(self):
        from schedule.models import PracticalBatch
        for roll in (1, 2, 10, 11, 12):
            Candidate.objects.create_user(email=f"roll{roll}@example.test", username=f"roll{roll}",
                og_code="TEST", academic_year_id=self.year.pk, course_id=self.course.pk,
                class_group_id=self.group.pk, semester_id=self.semester.pk, roll_number=str(roll))
        self.assertEqual(self.post("schedule", "practical-batches", {**self.scope, "batch_count": 2})["n"], 1)
        groups = list(PracticalBatch.objects.filter(**self.scope).order_by("name"))
        self.assertEqual([len(group.student_ids) for group in groups], [3, 2])
        self.assertFalse(set(groups[0].student_ids) & set(groups[1].student_ids))

    def test_practical_batch_assignment_and_timetable_validation(self):
        Candidate.objects.filter(pk=self.student.id).update(
            academic_year_id=self.year.id, course_id=self.course.id, class_group_id=self.group.id, semester_id=self.semester.id,
        )
        path = "practical-batches"
        a = self.post("schedule", path, {**self.scope, "name": "Batch A"})["data"]["id"]
        b = self.post("schedule", path, {**self.scope, "name": "Batch B"})["data"]["id"]
        self.get("schedule", path + "?" + urlencode({**self.scope, "roster": 1}), client=self.as_user(self.student), status=403)
        one = {"id": a, "student_ids": [str(self.student.id)]}
        duplicate = {"id": b, "student_ids": one["student_ids"]}
        self.post("schedule", path, {**self.scope, "assignments": [one, duplicate]}, status=400)
        self.post("schedule", path, {**self.scope, "assignments": [one, {**duplicate, "student_ids": []}]})
        result = self.get("schedule", path + "?" + urlencode({**self.scope, "roster": 1}))
        self.assertEqual(result["data"]["batches"][0]["student_ids"], one["student_ids"])
        self.assertEqual(result["data"]["students"][0]["id"], str(self.student.id))
        FacultyCourseAllocation.objects.create(**self.scope, subject_id=self.subject.id, faculty_id=str(self.teacher.id), og_code="TEST")
        Subject.objects.filter(pk=self.subject.id).update(subject_type="THEORY_PRACTICAL")
        template = self.post("schedule", "add-template", {**self.scope, "class_group_id": self.group.id, "template_name": "Practical"})
        slot_id = template["data"]["slots"][0]["id"]
        payload = {"slot_id": slot_id, "subject_id": self.subject.id, "faculty_id": str(self.teacher.id), "lecture_type": "PRACTICAL"}
        self.assertEqual(self.post("schedule", "slot-edit", payload)["n"], 0)
        self.assertEqual(self.post("schedule", "slot-edit", {**payload, "batch_id": a})["data"]["batch_id"], a)
        other = UserAdmin.objects.create_user(email="team@example.test", role=5, user_type=5, og_code="TEST")
        team = {**payload, "batch_id": a, "additional_faculty_ids": [str(other.pk)]}
        self.assertEqual(self.post("schedule", "slot-edit", team)["n"], 0)
        FacultyCourseAllocation.objects.create(**self.scope, subject_id=self.subject.id, faculty_id=str(other.id), og_code="TEST")
        self.assertEqual(self.post("schedule", "slot-edit", team)["n"], 1)
        slot = TimetableSlot.objects.get(pk=slot_id)
        self.assertEqual(slot.additional_teachers.get().faculty_id, str(other.pk))
        theory = self.post("schedule", "slot-edit", {**payload, "lecture_type": "THEORY", "batch_id": b})
        self.assertIsNone(theory["data"]["batch_id"])

    def test_enrollment_capacity_counts_students_across_semesters(self):
        CourseClass.objects.filter(course_id=self.course.id, class_id=self.group.id).update(max_enrollment=1)
        scope = {"academic_year_id": str(self.year.id), "course_id": str(self.course.id), "class_group_id": str(self.group.id)}
        Candidate.objects.filter(pk=self.student.id).update(**scope, semester_id=self.semester.id)
        self.student.refresh_from_db()
        other_semester = Semester.objects.create(semester_name="Semester 2", semester_number=2)
        self.assertIn("limit of 1", admission_capacity_error({**scope, "semester_id": other_semester.id}, "TEST"))
        self.assertIsNone(admission_capacity_error({**scope, "semester_id": other_semester.id}, "TEST", self.student))

    def test_staff_punch_requires_locations_and_protects_employee_records(self):
        teacher = self.as_user(self.teacher)
        coords = {"latitude": "18.6000000", "longitude": "73.8200000"}
        self.post("attendance", "staff-punch", {"action": "check_in"}, client=teacher, status=400)
        self.post("attendance", "staff-punch", {"action": "check_out", "location": coords}, client=teacher, status=400)
        with patch("attendance.staff_workspace.timezone.now", return_value=datetime(2026, 12, 9, 19, 0, tzinfo=utc_timezone.utc)):
            self.post("attendance", "staff-punch", {"action": "check_in", "location": coords}, client=teacher)
            self.post("attendance", "staff-punch", {"action": "check_in", "location": coords}, client=teacher, status=400)
        with patch("attendance.staff_workspace.timezone.now", return_value=datetime(2026, 12, 10, 2, 0, tzinfo=utc_timezone.utc)):
            result = self.post("attendance", "staff-punch", {"action": "check_out", "location": coords}, client=teacher)
        self.assertEqual(Decimal(str(result["data"]["total_hours"])), Decimal("7.00"))
        self.assertEqual(result["data"]["date"], "2026-12-10")
        self.get("attendance", f"staff-punch?faculty_id={self.admin.id}", client=teacher, status=403)
        self.assertEqual(self.get("attendance", f"staff-punch?faculty_id={self.teacher.id}")["data"][0]["check_out_location"]["latitude"], 18.6)

    def test_staff_import_and_payroll_apply_location_leave_and_holiday_rules(self):
        UserAdmin.objects.filter(pk=self.teacher.id).update(employee_code="EMP-1")
        header = ("employee_code,attendance_date,check_in,check_out,check_in_latitude,check_in_longitude,"
                  "check_out_latitude,check_out_longitude\n")
        data = header + "EMP-1,2026-12-01,09:00,17:00,18,73,18,73\n"
        with patch("attendance.staff_workspace.staff_today", return_value=date(2026, 12, 9)):
            self.post("attendance", "staff-attendance-import", {"file": SimpleUploadedFile("punches.csv", data.encode())}, format="multipart")
            self.post("attendance", "staff-attendance-import", {"file": SimpleUploadedFile("punches.csv", data.encode())}, format="multipart", status=400)
        self.assertEqual(FacultyAttendance.objects.get().check_out_location, {"latitude": 18, "longitude": 73})
        AttendanceHoliday.objects.create(holiday_date="2026-12-02", name="Holiday", og_code="TEST")
        FacultyAttendance.objects.create(faculty_id=str(self.teacher.id), attendance_date="2026-12-03",
            check_in=datetime(2026, 12, 3, 4, 0, tzinfo=utc_timezone.utc), og_code="TEST")
        LeaveType.objects.create(leave_type_name="Unpaid leave", is_paid=False, og_code="TEST")
        LeaveApplication.objects.create(applicant_id=str(self.teacher.id), leave_type="Unpaid leave", applicant_type="FACULTY",
            start_date="2026-12-04", end_date="2026-12-04", number_of_days=1, status="APPROVED", og_code="TEST")
        self.post("attendance", "staff-payroll", {"faculty_id": str(self.teacher.id), "month": "2026-12", "monthly_amount": "31000"})
        with patch("attendance.staff_workspace.staff_today", return_value=date(2026, 12, 5)):
            report = self.get("attendance", f"staff-payroll?faculty_id={self.teacher.id}&month=2026-12")["data"]
        self.assertEqual([row["status"] for row in report["rows"]], ["Present", "Holiday", "Missing check-out", "Unpaid leave"])
        self.assertEqual(Decimal(str(report["calculated_amount"])), Decimal("2000"))

    def test_staff_lecture_report_limits_hod_to_department(self):
        hod = UserAdmin.objects.create_user(email="hod@example.test", role=5, user_type=5, faculty_sub_role="HOD", department_id=10, og_code="TEST")
        other = UserAdmin.objects.create_user(email="other-department@example.test", role=5, user_type=5, department_id=20, og_code="TEST")
        UserAdmin.objects.filter(pk=self.teacher.id).update(department_id=10)
        for member in (self.teacher, other):
            plan = LessonPlan.objects.create(**self.scope, subject_id=self.subject.id, title=member.email,
                prepared_by=str(member.id), total_planned_lectures=2, og_code="TEST")
            LessonPlanUnit.objects.create(lesson_plan_id=plan.id, unit_title="Arrays", unit_number=1, status="COMPLETE", og_code="TEST")
        self.get("schedule", "staff-lecture-report", client=self.as_user(self.teacher), status=403)
        report = self.get("schedule", "staff-lecture-report", client=self.as_user(hod))
        self.assertEqual([row["title"] for row in report["data"]], [self.teacher.email])
        self.assertEqual(report["data"][0]["complete"], 1)
        self.assertEqual(self.get("schedule", "staff-lecture-report")["count"], 2)


    def test_hr_login_and_permission_scoped_leave_view(self):
        MainRoles.objects.create(id=5, name="Faculty")
        designation = self.post("usermanagement", "add-designation", {"role_name": "HR", "role_code": "HR"})["data"]
        fields = {"first_name": "Riya", "last_name": "Patel", "email": "hr-login@example.test",
                  "mobilenumber": "1234567891", "employee_code": "HR-001", "languages": [],
                  "designation": designation["id"], "faculty_sub_role": "TEACHER"}
        self.assertEqual(self.post("adminauth", "add-faculty", fields)["n"], 0)
        credentials = {"username": fields["email"], "password": "Campus-Example!1054", "role": 5, "account_type": "HR"}
        created = self.post("adminauth", "add-faculty", {**fields, "new_password": credentials["password"]})
        self.assertEqual(created["n"], 1, created)
        login = self.post("adminauth", "login", credentials, client=APIClient())
        self.assertTrue(login.get("token"), login.get("msg"))
        self.assertTrue(login["data"]["is_hr"])
        self.assertFalse(login["data"]["is_teaching"])
        self.assertEqual(login["data"]["faculty_sub_role"], "STAFF")
        other = {**credentials, "username": self.teacher.email, "password": "Test-portal-483!"}
        self.assertEqual(self.post("adminauth", "login", other, client=APIClient())["n"], 0)
        hr = UserAdmin.objects.get(pk=created["data"]["id"])
        viewer = self.as_user(hr)
        LeaveType.objects.create(og_code="TEST", leave_type_name="Casual Leave", is_paid=True)
        self.teacher.college_id = hr.college_id
        self.teacher.save(update_fields=["college_id"])
        leave = self.post("attendance", "apply-leave", {"leave_type": "Casual Leave", "reason": "Personal",
            "start_date": "2026-08-10", "end_date": "2026-08-10"}, client=self.as_user(self.teacher))["data"]
        self.assertEqual(LeaveApplication.objects.get(pk=leave["id"]).college_id, hr.college_id)
        self.assertTrue(PortalNotification.objects.filter(recipient_id=hr.id, title="Leave application received").exists())
        self.assertEqual(self.post("attendance", "leave-list", client=viewer)["data"], [])
        menu = MenuDetails.objects.create(menu_path="/admin/leave-management", menu_name="Leave Management")
        Permissions.objects.create(role_id=designation["id"], menu_id=menu.id)
        rows = self.post("attendance", "leave-list", client=viewer)["data"]
        self.assertEqual([row["review_stages"] for row in rows], [[]])
        self.assertEqual(self.post("attendance", "review-leave", {"id": leave["id"], "level": "ADMIN",
            "status": "APPROVED"}, client=viewer)["n"], 0)
        LeaveApplication.objects.filter(pk=leave["id"]).update(college_id="another")
        self.assertEqual(self.post("attendance", "leave-list", client=viewer)["data"], [])
        Designation.objects.filter(pk=designation["id"]).update(is_active=False)
        self.assertEqual(self.post("adminauth", "login", credentials, client=APIClient())["n"], 0)

    def test_employee_master_saves_the_rate_used_by_payroll(self):
        employee_fields = {
            "first_name": "Meera", "last_name": "Shah", "email": "payroll-new@example.test",
            "mobilenumber": "1234567890", "employee_code": "SAL-001", "languages": [],
            "monthly_salary": "42000.50",
        }
        with patch("adminauth.views.staff_today", return_value=date(2026, 12, 10)):
            created = self.post("adminauth", "add-faculty", employee_fields)
            self.assertEqual(created["n"], 1, created.get("msg"))
            employee_id = created["data"]["id"]
            employee = UserAdmin.objects.get(pk=employee_id)
            previous_token = UserAdminToken.objects.create(user_id=str(employee.pk), authToken=employee.token)
            unauthorized = self.post("adminauth", "update-faculty", {
                **{key: value for key, value in employee_fields.items() if key != "monthly_salary"},
                "facultyid": employee_id, "new_password": "Private-Campus!2048",
            }, client=self.as_user(self.teacher), status=403)
            self.assertEqual(unauthorized["n"], 0)
            past_rate = FacultySalaryRate.objects.create(
                faculty_id=employee_id, og_code="TEST", effective_month=date(2026, 11, 1),
                monthly_amount=Decimal("40000.00"),
            )
            failed = self.post("adminauth", "update-faculty", {
                **employee_fields, "facultyid": employee_id, "monthly_salary": "-5",
            })
            self.assertEqual(failed["n"], 0)
            denied = self.post("adminauth", "update-faculty", {
                **employee_fields, "facultyid": employee_id, "monthly_salary": "1.00",
            }, client=self.as_user(self.teacher))
            self.assertEqual(denied["n"], 0)
            result = self.post("adminauth", "update-faculty", {
                **employee_fields, "facultyid": employee_id, "monthly_salary": "45000.25",
                "new_password": "Private-Campus!2048",
            })
            self.assertEqual(result["n"], 1, result.get("msg"))
            self.assertNotIn("password", result["data"])
            employee.refresh_from_db()
            self.assertTrue(employee.check_password("Private-Campus!2048"))
            previous_token.refresh_from_db()
            self.assertFalse(previous_token.isActive)

        past_rate.refresh_from_db()
        self.assertEqual(past_rate.monthly_amount, Decimal("40000.00"))
        self.assertEqual(FacultySalaryRate.objects.get(
            faculty_id=employee_id, effective_month=date(2026, 12, 1),
        ).monthly_amount, Decimal("45000.25"))

        UserAdmin.objects.filter(pk__in=[self.admin.id, self.teacher.id]).update(name="Existing staff")
        with patch("adminauth.views.staff_today", return_value=date(2026, 12, 10)):
            employees = self.get("adminauth", "faculty-list?include_salary=1")["data"]
            record = next(item for item in employees if item["id"] == employee_id)
            self.assertEqual(record["monthly_salary"], "45000.25")
            public_rows = self.get("adminauth", "faculty-list?include_salary=1", client=self.as_user(self.teacher))["data"]
            self.assertTrue(all("monthly_salary" not in row for row in public_rows))

        with patch("attendance.staff_workspace.staff_today", return_value=date(2026, 12, 10)):
            payroll = self.get("attendance", f"staff-payroll?faculty_id={employee_id}&month=2026-12")
        self.assertEqual(Decimal(str(payroll["data"]["monthly_amount"])), Decimal("45000.25"))


    def test_faculty_limit_counts_distinct_subjects_across_classes(self):
        division = ClassGroup.objects.create(class_name="Division B", semester_ids=[self.semester.id], og_code="TEST")
        CourseClass.objects.create(course_id=self.course.id, class_id=division.id, og_code="TEST")
        second = Subject.objects.create(subject_name="Data Structures", subject_code="CS2", og_code="TEST")
        third = Subject.objects.create(subject_name="Databases", subject_code="CS3", og_code="TEST")
        for subject in (self.subject, second, third):
            CourseSubjects.objects.create(course_id=self.course.id, subject_id=subject.id, semester_no=self.semester.id, og_code="TEST")
        endpoint = "allocate-subjects-to-faculty"
        payload = {**self.scope, "faculty_id": str(self.teacher.id), "subject_ids": [self.subject.id, second.id]}
        self.assertEqual(self.post("course", endpoint, payload)["n"], 1)
        self.assertEqual(self.post("course", endpoint, {**payload, "class_id": division.id, "subject_ids": [self.subject.id]})["n"], 1)
        attempted = self.post("course", endpoint, {**payload, "class_id": division.id, "subject_ids": [third.id]})
        self.assertEqual(attempted["n"], 0)
        self.assertIn("at most two", attempted["msg"])
        self.assertSetEqual(set(FacultyCourseAllocation.objects.filter(isActive=True).values_list("subject_id", flat=True)),
                            {self.subject.id, second.id})

    def test_leave_type_and_designation_allowance_crud(self):
        designation = Designation.objects.create(og_code="TEST", role_name="Lecturer", role_code="LECT")
        teacher = self.as_user(self.teacher)
        type_payload = {"leave_type_name": "Test sick leave", "is_paid": True}
        created = self.post("attendance", "add-leave-type", type_payload)
        self.assertEqual(created["n"], 1, created)
        type_id = created["data"]["id"]
        self.assertEqual(self.post("attendance", "add-leave-type", type_payload)["n"], 0)
        self.assertEqual(self.post("attendance", "update-leave-type", {"id": type_id, "description": "Medical leave"})["n"], 1)
        types = self.get("attendance", "leave-type-list", client=teacher)["data"]
        self.assertEqual(next(row for row in types if row["id"] == type_id)["description"], "Medical leave")

        policy = {
            "leave_type_id": type_id, "designation_id": designation.id, "academic_year_id": self.year.id,
            "allowed": 5, "carry_forward_cap": 2,
        }
        self.assertEqual(self.post("attendance", "add-leave-allotment", {**policy, "allowed": -1})["n"], 0)
        added = self.post("attendance", "add-leave-allotment", policy)
        self.assertEqual(added["n"], 1, added)
        policy_id = added["data"]["id"]
        self.assertEqual(self.post("attendance", "add-leave-allotment", policy)["n"], 0)
        self.assertEqual(self.post("attendance", "update-leave-allotment", {"id": policy_id, "allowed": 6})["n"], 1)
        listed = self.get("attendance", "leave-allotment-list")["data"]
        self.assertEqual(Decimal(str(next(row for row in listed if row["id"] == policy_id)["allowed"])), Decimal("6"))
        self.assertEqual(self.post("attendance", "delete-leave-allotment", {"id": policy_id}, client=teacher)["n"], 0)
        self.assertEqual(self.post("attendance", "delete-leave-allotment", {"id": policy_id})["n"], 1)
        self.assertEqual(self.get("attendance", "leave-allotment-list")["data"], [])
        self.assertEqual(self.post("attendance", "delete-leave-type", {"id": type_id})["n"], 1)
        self.assertEqual(self.get("attendance", "leave-type-list", client=teacher)["data"], [])

    def test_leave_cover_acceptance_then_single_review_and_lock(self):
        designation = Designation.objects.create(role_code="LECTURER", role_name="Lecturer", og_code="TEST")
        UserAdmin.objects.filter(pk=self.teacher.id).update(designation=designation.id, department_id=11)
        self.teacher.refresh_from_db()
        hod = UserAdmin.objects.create_user(email="leave-hod@example.test", role=5, user_type=5,
            faculty_sub_role="HOD", department_id=11, og_code="TEST")
        substitute = UserAdmin.objects.create_user(email="cover@example.test", role=5, user_type=5,
            faculty_sub_role="TEACHER", department_id=11, og_code="TEST")
        teacher = self.as_user(self.teacher)
        group = Designation.objects.create(og_code="TEST", role_code="ADMIN_PORTAL", role_name="Admin")
        menu = MenuDetails.objects.create(menu_path="/admin/leave-management", menu_name="Leave Management")
        Permissions.objects.create(role_id=group.pk, menu_id=menu.pk)
        kind = self.post("attendance", "add-leave-type", {"leave_type_name": "Annual leave", "is_paid": True})["data"]
        allotment = self.post("attendance", "add-leave-allotment", {
            "leave_type_id": kind["id"], "designation_id": designation.id, "academic_year_id": self.year.id,
            "allowed": 8, "carry_forward_cap": 2,
        })
        self.assertEqual(allotment["n"], 1, allotment)
        template = self.post("schedule", "add-template", {
            **self.scope, "class_group_id": self.group.id, "template_name": "Leave week", "days": [3], "periods_per_day": 1,
        })
        slot_id = template["data"]["slots"][0]["id"]
        TimetableSlot.objects.filter(pk=slot_id).update(faculty_id=str(self.teacher.id), subject_id=str(self.subject.id))
        FacultyCourseAllocation.objects.create(**self.scope, subject_id=self.subject.id, faculty_id=str(substitute.id), og_code="TEST")
        day = "2026-12-10"
        request = {"leave_type": "Annual leave", "start_date": day, "end_date": day, "reason": "Test leave"}
        preview = self.post("attendance", "leave-timetable", request, client=teacher)
        self.assertEqual(preview["data"][0]["slot_id"], slot_id)
        self.assertEqual(self.post("attendance", "apply-leave", request, client=teacher)["n"], 0)
        request["adjacent_assignments"] = [{"date": day, "slot_id": slot_id, "faculty_id": str(substitute.id)}]
        result = self.post("attendance", "apply-leave", request, client=teacher)
        self.assertEqual(result["n"], 1, result)
        leave_id = result["data"]["id"]
        self.assertEqual(self.post("attendance", "leave-list")["data"], [])
        self.assertEqual(self.get("adminauth", "notifications")["data"][0]["title"], "Leave application received")
        cover_notices = self.get("adminauth", "notifications", client=self.as_user(substitute))
        self.assertEqual([row["title"] for row in cover_notices["data"]], ["Lecture cover requested"])
        self.assertEqual(self.post("attendance", "leave-list", client=self.as_user(hod))["data"], [])
        self.assertEqual(self.post("attendance", "review-leave", {"id": leave_id, "level": "ADMIN", "status": "APPROVED"})["n"], 0)
        incoming = self.get("attendance", "leave-cover-requests", client=self.as_user(substitute))["data"]
        self.assertEqual(len(incoming), 1)
        self.assertEqual(self.post("attendance", "leave-cover-requests", {
            "id": incoming[0]["id"], "status": "DECLINED",
        }, client=self.as_user(substitute))["n"], 1)
        replacement = UserAdmin.objects.create_user(email="replacement@example.test", role=5, user_type=5,
            faculty_sub_role="TEACHER", department_id=11, og_code="TEST")
        FacultyCourseAllocation.objects.create(**self.scope, subject_id=self.subject.id, faculty_id=str(replacement.id), og_code="TEST")
        other_subject = Subject.objects.create(subject_name="Algorithms", subject_code="CS2", og_code="TEST")
        FacultyCourseAllocation.objects.create(**self.scope, subject_id=other_subject.id, faculty_id=str(replacement.id), og_code="TEST")
        request["adjacent_assignments"][0]["faculty_id"] = str(replacement.id)
        updated = self.post("attendance", "update-leave", {"id": leave_id, **request}, client=teacher)
        self.assertEqual(updated["n"], 1, updated)
        substitute = replacement
        incoming = self.get("attendance", "leave-cover-requests", client=self.as_user(substitute))["data"]
        self.assertEqual(self.post("attendance", "leave-cover-requests", {
            "id": incoming[0]["id"], "status": "ACCEPTED",
        }, client=self.as_user(substitute))["n"], 0)
        self.assertEqual(len(incoming[0]["subjects"]), 2)
        self.assertEqual(self.post("attendance", "leave-cover-requests", {
            "id": incoming[0]["id"], "status": "ACCEPTED", "subject_id": other_subject.pk,
        }, client=self.as_user(substitute))["n"], 1)
        self.assertEqual(self.post("attendance", "leave-list")["data"][0]["id"], leave_id)
        self.assertEqual(self.get("adminauth", "notifications")["data"][0]["destination"], "leave_review")
        preview = self.get("schedule", f"my-timetable?date={day}", client=self.as_user(substitute))["data"][0]
        self.assertTrue(preview["pending_approval"])
        self.assertEqual(preview["subject_id"], other_subject.pk)
        hod_review = self.post("attendance", "review-leave", {"id": leave_id, "level": "HOD", "status": "APPROVED"}, client=self.as_user(hod))
        self.assertEqual(hod_review["data"]["status"], "PENDING")
        decision = self.post("attendance", "review-leave", {"id": leave_id, "level": "ADMIN", "status": "APPROVED", "paid_days": 1})
        self.assertEqual(decision["data"]["status"], "APPROVED")
        applicant_notices = self.get("adminauth", "notifications", client=teacher)
        self.assertEqual([row["title"] for row in applicant_notices["data"]],
                         ["Leave approved", "HOD approved leave", "Lecture cover accepted", "Lecture cover declined"])
        self.assertEqual(self.post("attendance", "delete-leave", {"id": leave_id}, client=teacher)["n"], 0)
        self.assertEqual(self.post("attendance", "update-leave", {"id": leave_id, **request}, client=teacher)["n"], 0)
        self.assertEqual(self.get("schedule", f"my-timetable?date={day}", client=teacher)["data"], [])
        covered = self.get("schedule", f"my-timetable?date={day}", client=self.as_user(substitute))["data"]
        self.assertEqual(covered[0]["timetable_slot_id"], slot_id)
        self.assertEqual(covered[0]["subject_id"], other_subject.pk)
        self.assertEqual(TimetableSlot.objects.get(pk=slot_id).subject_id, str(self.subject.pk))
        self.assertEqual(self.post("attendance", "my-leave-balance", {"academic_year_id": self.year.id}, client=teacher)["data"][0]["available"], 7)


        plan = LessonPlan.objects.create(**self.scope, subject_id=other_subject.id, title="Coverage lesson",
            prepared_by=str(substitute.id), og_code="TEST")
        unit = LessonPlanUnit.objects.create(lesson_plan_id=plan.id, unit_number=1, unit_title="Arrays", planned_lectures=2, og_code="TEST")
        scope = {**self.scope, "date": day, "subject_id": other_subject.id, "timetable_slot_id": slot_id}
        sub_client = self.as_user(substitute)
        listed = self.post("course", "get-lesson-plan-units-for-the-day", scope, client=sub_client)
        self.assertEqual(listed["data"][0]["id"], unit.id)
        saved = self.post("schedule", "save-new-lecture-entry", {
            **scope, "lecture_date": day, "teaching_method": "Demonstration",
            "lesson_plan_units": [{"unit_id": unit.id, "status": "INCOMPLETE", "lecture_count": "1.0"}],
        }, client=sub_client)
        self.assertEqual(saved["n"], 1, saved)
        self.assertEqual(LectureEntry.objects.get(timetable_slot_id=slot_id).faculty_id, str(substitute.id))

    def test_leave_choices_require_active_master_records(self):
        teacher = self.as_user(self.teacher)
        LeaveType.objects.create(og_code="TEST", leave_type_name="Paid Leave", is_paid=False)
        LeaveType.objects.create(og_code="TEST", leave_type_name="Medical Leave", isActive=False)
        LeaveType.objects.create(og_code="OTHER", leave_type_name="Casual Leave")
        types = self.post("attendance", "leave-type-list", client=teacher)["data"]
        self.assertEqual([item["leave_type_name"] for item in types], ["Paid Leave"])
        balances = self.post("attendance", "my-leave-balance", {"academic_year_id": self.year.id}, client=teacher)
        self.assertEqual([row["leave_type"] for row in balances["data"]], ["Paid Leave"])
        for name in ("Unpaid (salary deduction)", "Medical Leave", "Casual Leave"):
            result = self.post("attendance", "apply-leave", {"leave_type": name, "reason": "Personal",
                "start_date": "2026-08-10", "end_date": "2026-08-12"}, client=teacher)
            self.assertEqual(result["n"], 0)
            self.assertIn("Leave Type Master", result["msg"])

    def test_medical_once_per_july_year_and_office_mail(self):
        LeaveType.objects.create(og_code="TEST", leave_type_name="Medical Leave", is_paid=True)
        hr = Designation.objects.create(role_code="HR", role_name="HR", og_code="TEST")
        officer = UserAdmin.objects.create_user(email="hr@example.test", designation=hr.pk, role=5, og_code="TEST")
        def apply(start, end):
            return self.post("attendance", "apply-leave", {"leave_type": "Medical Leave",
                "start_date": start, "end_date": end, "reason": "Medical"}, client=self.as_user(self.teacher))
        self.assertEqual(apply("2026-06-01", "2026-06-02")["n"], 0)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(apply("2026-06-03", "2026-06-05")["n"], 1)
        self.assertEqual(set(mail.outbox[-1].bcc), {officer.email, self.admin.email})
        self.assertTrue(PortalNotification.objects.filter(recipient_id=officer.id).exists())
        self.assertEqual(apply("2026-06-10", "2026-06-13")["n"], 0)
        self.assertEqual(apply("2026-07-01", "2026-07-03")["n"], 1)

    def test_casual_accrual_and_deductions(self):
        LeaveType.objects.create(og_code="TEST", leave_type_name="Casual Leave", is_paid=True)
        LeaveType.objects.create(og_code="TEST", leave_type_name="Paid Leave", is_paid=True)
        def approve(start, end, paid, kind="Casual Leave"):
            result = self.post("attendance", "apply-leave", {"leave_type": kind, "start_date": start,
                "end_date": end, "reason": "Personal"}, client=self.as_user(self.teacher))
            self.assertEqual(result["n"], 1, result)
            review = {"id": result["data"]["id"], "level": "ADMIN", "status": "APPROVED"}
            self.assertEqual(self.post("attendance", "review-leave", {**review, "paid_days": paid + 1})["n"], 0)
            result = self.post("attendance", "review-leave", {**review, "paid_days": paid})
            self.assertEqual(result["n"], 1, result)
            self.assertEqual(Decimal(result["data"]["leave_allocations"][0]["paid_days"]), paid)
        approve("2026-08-03", "2026-08-07", 4)
        approve("2026-08-10", "2026-08-11", 0)
        approve("2026-09-01", "2026-09-03", 2)
        approve("2026-09-07", "2026-09-07", 0, "Paid Leave")
        approve("2027-07-05", "2027-07-07", 2)

    def test_student_attendance_by_subject_class_and_excel(self):
        for number, absent in enumerate([False, True], start=1):
            CandidateAttendance.objects.create(**self.scope, candidate_id=str(self.student.pk), og_code="TEST",
                subject_id=self.subject.pk, attendance_date=date(2026, 7, number), absent=absent,
                updatedAt=datetime(2026, 7, number, tzinfo=utc_timezone.utc))
        path = "/api/reports/academic/students?class_id=" + str(self.group.pk)
        client = self.as_user(self.admin)
        for group in ("subject", "class"):
            report = client.get(path + "&group=" + group).data["data"]
            self.assertEqual(report["rows"][0][-4:], [2, 1, 1, 50])
            self.assertEqual("Subject" in report["headers"], group == "subject")
        from openpyxl import load_workbook
        excel = client.get(path + "&export=excel")
        sheet = load_workbook(BytesIO(b"".join(excel.streaming_content))).active
        self.assertEqual(sheet.cell(2, sheet.max_column).value, 50)

    def test_leave_without_hod_can_be_rejected_at_one_stage(self):
        UserAdmin.objects.filter(pk=self.teacher.id).update(department_id=None)
        leave = LeaveApplication.objects.create(applicant_type="faculty", applicant_id=str(self.teacher.id),
            leave_type="Personal leave", start_date="2026-12-11", end_date="2026-12-11",
            status="PENDING", reason="Test leave", number_of_days=1, og_code="TEST")
        outcome = self.post("attendance", "review-leave", {"id": leave.id, "level": "HOD", "status": "REJECTED"})
        self.assertEqual(outcome["data"]["status"], "REJECTED")
        self.assertEqual(self.post("attendance", "delete-leave", {"id": leave.id}, client=self.as_user(self.teacher))["n"], 0)

    def test_staff_import_rejects_invalid_workbook_without_saving_records(self):
        binary = BytesIO()
        with ZipFile(binary, "w"):
            pass
        workbook = SimpleUploadedFile("attendance.xlsx", binary.getvalue())
        self.post("attendance", "staff-attendance-import", {"file": workbook}, format="multipart", status=400)
        self.assertFalse(FacultyAttendance.objects.exists())

    def test_staff_excel_import_accepts_the_sample_layout(self):
        from io import BytesIO
        from openpyxl import load_workbook
        UserAdmin.objects.filter(pk=self.teacher.id).update(employee_code="EMP-EXCEL")
        sample = self.client.get("/api/reports/upload-sample/staff-attendance")
        workbook = load_workbook(BytesIO(b"".join(sample.streaming_content)))
        workbook.active.append(["EMP-EXCEL", date(2026, 12, 1), "09:00", "17:00", 18.6, 73.8, 18.6, 73.8])
        output = BytesIO()
        workbook.save(output)
        workbook.close()
        with patch("attendance.staff_workspace.staff_today", return_value=date(2026, 12, 10)):
            imported = self.post("attendance", "staff-attendance-import", {
                "file": SimpleUploadedFile("punches.xlsx", output.getvalue())
            }, format="multipart")
        self.assertEqual(imported["n"], 1, imported)
        self.assertEqual(FacultyAttendance.objects.get().total_hours, Decimal("8.00"))

    def test_leave_carry_cap_uses_prior_designation_and_new_full_allowance(self):
        from attendance.leave_rules import leave_balances
        previous = AcademicYear.objects.create(academic_year_name="2025-26", og_code="TEST",
            start_date="2025-06-01", end_date="2026-05-31")
        old = Designation.objects.create(role_code="OLD", role_name="Old", og_code="TEST")
        new = Designation.objects.create(role_code="NEW", role_name="New", og_code="TEST")
        sick = LeaveType.objects.create(leave_type_name="Sick leave", og_code="TEST", is_paid=True)
        LeaveTypeAllotment.objects.create(academic_year_id=previous.id, designation_id=old.id, leave_type_id=sick.id, allowed=6, og_code="TEST")
        LeaveTypeAllotment.objects.create(academic_year_id=self.year.id, designation_id=new.id, leave_type_id=sick.id,
            allowed=12, carry_forward_cap=3, og_code="TEST")
        LeaveDesignationChange.objects.create(employee_id=self.teacher.id, previous_designation_id=old.id,
            effective_date="2026-07-05", og_code="TEST")
        UserAdmin.objects.filter(pk=self.teacher.id).update(designation=new.id)
        self.teacher.refresh_from_db()
        for start, end in (("2026-02-01", "2026-02-02"), ("2026-06-10", "2026-06-11")):
            LeaveApplication.objects.create(applicant_type="faculty", applicant_id=str(self.teacher.id), leave_type=sick.leave_type_name,
                start_date=start, end_date=end, status="APPROVED", reason="Test", number_of_days=2, og_code="TEST")
        year = AcademicYear.objects.get(pk=self.year.id)
        balance = leave_balances(self.teacher, year)[0]
        self.assertEqual(balance["carried_forward"], 3)
        self.assertEqual(balance["available"], 13)

    def test_salary_slip_privacy_and_excel_samples(self):
        from io import BytesIO
        from openpyxl import load_workbook
        FacultySalaryRate.objects.create(faculty_id=self.teacher.id, og_code="TEST",
            effective_month="2026-11-01", monthly_amount=Decimal("30000.00"))
        client = self.as_user(self.teacher)
        report = self.get("reports", f"academic/salary?month=2026-11&faculty_id={self.admin.id}", client=client)["data"]
        self.assertEqual(report["rows"][3][1], 30000)
        self.get("reports", "academic/admissions", client=client, status=403)
        self.get("reports", "upload-sample/staff-attendance", client=client, status=403)
        response = self.client.get("/api/reports/upload-sample/lesson-plan-lectures")
        workbook = load_workbook(BytesIO(b"".join(response.streaming_content)), read_only=True)
        try:
            self.assertEqual(next(workbook.active.values), ("Unit", "Details", "LectureNo", "Reference",
                                                            "TeachingMethod", "ScheduleDate", "COMapping", "Remarks"))
        finally:
            workbook.close()


    def test_single_leave_type_and_admin_pay_split(self):
        designation = Designation.objects.create(role_code="MIX", role_name="Lecturer", og_code="TEST")
        UserAdmin.objects.filter(pk=self.teacher.id).update(designation=designation.id)
        self.teacher.refresh_from_db()
        for name in ("Paid leave", "Casual leave"):
            kind = LeaveType.objects.create(leave_type_name=name, og_code="TEST", is_paid=True)
            LeaveTypeAllotment.objects.create(academic_year_id=self.year.id, designation_id=designation.id,
                leave_type_id=kind.id, allowed=2, og_code="TEST")
        request = {"start_date": "2026-12-07", "end_date": "2026-12-12", "reason": "Test ordered allocation",
                   "leave_allocations": [{"leave_type": "Paid leave", "days": 2}, {"leave_type": "Casual leave", "days": 2},
                                         {"leave_type": "Unpaid (salary deduction)", "days": 2}]}
        teacher = self.as_user(self.teacher)
        result = self.post("attendance", "apply-leave", request, client=teacher)
        self.assertEqual(result["n"], 0)
        del request["leave_allocations"]
        request["leave_type"] = "Casual leave"
        result = self.post("attendance", "apply-leave", request, client=teacher)
        self.assertEqual(result["n"], 1, result)
        approved = self.post("attendance", "review-leave", {"id": result["data"]["id"], "level": "ADMIN", "status": "APPROVED", "paid_days": 4})
        self.assertEqual(approved["data"]["status"], "APPROVED")
        with patch("attendance.staff_workspace.staff_today", return_value=date(2026, 12, 14)):
            data = self.get("attendance", f"staff-payroll?faculty_id={self.teacher.id}&month=2026-12")["data"]
        self.assertEqual([row["status"] for row in data["rows"][6:11]], ["Paid leave"] * 4 + ["Unpaid leave"])


    def test_current_academic_year_switch_clears_previous_current(self):
        AcademicYear.objects.filter(pk=self.year.id).update(is_current=True, status=True)
        next_year = AcademicYear.objects.create(academic_year_name="2027-28", og_code="TEST",
            start_date="2027-06-01", end_date="2028-05-31", status=False)
        response = self.post("master", "set-academicyear-status", {"id": next_year.id})
        self.assertEqual(response["n"], 1, response)
        self.assertEqual(list(AcademicYear.objects.filter(og_code="TEST", is_current=True).values_list("id", flat=True)), [next_year.id])
        next_year.refresh_from_db()
        self.assertTrue(next_year.status)
        self.assertFalse(AcademicYear.objects.get(pk=self.year.id).status)


    def test_staff_attendance_period_filter_preserves_today_record(self):
        from datetime import datetime
        from django.utils import timezone
        for day in ("2025-01-10", "2026-02-15", "2026-12-09", "2026-12-10"):
            FacultyAttendance.objects.create(faculty_id=str(self.teacher.id), og_code="TEST", attendance_date=day,
                check_in=timezone.make_aware(datetime.fromisoformat(day + "T09:00")))
        with patch("attendance.staff_workspace.staff_today", return_value=date(2026, 12, 10)):
            client = self.as_user(self.teacher)
            filtered = self.get("attendance", "staff-punch?date=2026-02-15", client=client)
            self.assertEqual([row["date"] for row in filtered["data"]], ["2026-02-15"])
            self.assertEqual(filtered["today_record"]["date"], "2026-12-10")
            self.assertEqual(len(self.get("attendance", "staff-punch?month=2026-12", client=client)["data"]), 2)
            self.assertEqual(len(self.get("attendance", "staff-punch?year=2026", client=client)["data"]), 3)
            self.get("attendance", "staff-punch?month=2026-12&year=2026", client=client, status=400)

    def test_e_resources_admin_crud_and_published_catalog(self):
        url = "/api/course/electronic-resources"
        teacher = self.as_user(self.teacher)
        student = self.as_user(self.student)
        payload = {"title": "Introduction to Computing", "category": "COURSE", "url": "https://example.test/course", "is_published": False}
        self.assertEqual(teacher.post(url, payload, format="json").status_code, 403)
        result = self.client.post(url, payload, format="json")
        self.assertEqual(result.status_code, 201, result.data)
        detail = url + "/" + str(result.data["data"]["id"])
        self.assertEqual(student.get(detail).status_code, 404)
        self.assertEqual(self.client.patch(detail, {"is_published": True, "author": "Sample Faculty"}, format="json").status_code, 200)
        listed = student.get(url + "?search=computing&category=COURSE")
        self.assertEqual(listed.data["count"], 1)
        self.assertEqual(teacher.get(detail).status_code, 200)
        self.assertEqual(self.client.patch(detail, {"url": "javascript:alert(1)"}, format="json").status_code, 400)
        self.assertEqual(self.client.delete(detail).status_code, 200)
        self.assertEqual(student.get(detail).status_code, 404)

    def test_admin_can_submit_own_leave_and_export_staff_salary(self):
        LeaveType.objects.create(og_code="TEST", leave_type_name="Paid Leave", is_paid=False)
        from decimal import Decimal
        from attendance.models import FacultySalaryRate
        result = self.post("attendance", "apply-leave", {
            "start_date": "2026-12-10", "end_date": "2026-12-10", "reason": "Personal work",
            "leave_type": "Paid Leave",
        })
        self.assertEqual(result["n"], 1, result)
        self.assertEqual(result["data"]["applicant_type"], "admin")
        FacultySalaryRate.objects.create(faculty_id=self.admin.id, og_code="TEST",
            effective_month="2026-11-01", monthly_amount=Decimal("40000"))
        response = self.client.get(f"/api/reports/academic/salary?faculty_id={self.admin.id}&month=2026-11&export=excel")
        self.assertEqual(response.status_code, 200)
        self.assertIn("spreadsheetml", response["Content-Type"])
        self.assertTrue(b"".join(response.streaming_content).startswith(b"PK"))
