from datetime import date
from unittest.mock import patch

from django.core import mail
from django.test import TestCase
from rest_framework.test import APIClient

from adminauth.models import Country, MainRoles, MenuDetails, Permissions, UserAdmin
from candidate.models import AdmissionApplication, Candidate
from course.models import Course, CourseClass, CourseSubjects, FacultyCourseAllocation, LessonPlan, LessonPlanUnit, StudentSubjectAllocation, Subject
from enrollments.models import Enrollments
from master.models import AcademicYear, ClassGroup, Semester
from questionbank.models import Question
from schedule.models import LectureEntry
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

    def test_timetable_to_attendance_and_published_material(self):
        teacher = self.as_user(self.teacher)
        student = self.as_user(self.student)
        plan = LessonPlan.objects.create(
            **self.scope, subject_id=self.subject.id, title="Programming", prepared_by=str(self.teacher.id), og_code="TEST",
        )
        unit = LessonPlanUnit.objects.create(lesson_plan_id=plan.id, unit_title="Arrays", unit_number=1,
            planned_lectures=2, og_code="TEST")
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
        self.assertEqual(self.get("schedule", "my-timetable?date=2026-12-10", client=teacher)["data"][0]["timetable_slot_id"], slot_id)
        lecture = {**self.scope, "lecture_date": "2026-12-10", "timetable_slot_id": slot_id,
                   "subject_id": self.subject.id, "teaching_method": "Demonstration",
                   "lesson_plan_units": [{"unit_id": unit.id, "status": "INCOMPLETE", "lecture_count": "1.0"}]}
        self.assertEqual(self.post("schedule", "save-new-lecture-entry", lecture, client=teacher)["n"], 1)
        self.assertEqual(self.post("schedule", "save-new-lecture-entry", lecture, client=teacher)["n"], 0)
        attendance = {"attendance_date": lecture["lecture_date"], "timetable_slot_id": slot_id,
                      "candidate_id": str(self.student.id), "attendance_status": "PRESENT"}
        self.assertEqual(self.post("attendance", "mark-candidate-attendance", attendance, client=teacher)["n"], 1)
        saved = LectureEntry.objects.get(timetable_slot_id=slot_id)
        roster = self.post("schedule", "get-students-list-for-the-lecture", {"register_scope": "college", "lecture_entry_id": saved.id})
        self.assertEqual(roster["data"][0]["attendance_percentage"], 100)
        material = {"lecture_entry_id": saved.id, "lesson_plan_unit_id": unit.id,
                    "title": "Arrays recap", "material_type": "TEXT", "material_text": "Practise indexing."}
        upload = self.post("course", "upload-study-material", material, client=teacher, format="multipart")
        self.assertEqual(upload["n"], 1, upload)
        self.assertEqual(self.get("course", "study-material-library", client=student)["count"], 0)
        self.post("course", f"study-material-library/{upload['data']['id']}/publication", {"published": True})
        self.assertEqual(self.get("course", "study-material-library", client=student)["data"][0]["title"], "Arrays recap")
        with patch("adminauth.dashboard.timezone.localdate", return_value=date(2026, 12, 10)):
            stats = self.get("adminauth", "dashboard-statistics?weeks=4", client=student)["data"]
        self.assertEqual(stats["attendance"], {"present": 1, "absent": 0, "marked": 1})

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

    def test_report_calculates_active_and_inactive_colleges(self):
        UserAdmin.objects.create(name="Main college", user_type=3, is_parent_college=True, status=True, og_code="TEST")
        UserAdmin.objects.create(name="Closed college", user_type=4, status=False, og_code="TEST")
        counts = self.post("reports", "get-college-report-counts-api")["data"]
        self.assertEqual((counts["total_active_colleges"], counts["total_inactive_colleges"]), (1, 1))
