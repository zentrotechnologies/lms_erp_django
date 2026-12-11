from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from adminauth.models import CollegeCourses, MenuDetails, Permissions, UserAdmin, UserAdminToken
from attendance.models import CandidateAttendance, LeaveType, LeaveTypeAllotment
from candidate.models import Candidate
from course.models import Course, CourseSubjects, StudentSubjectAllocation, Subject
from master.models import AcademicYear, ClassGroup, College, Department, OrganizationCollegeSettings, Semester
from schedule.models import LectureEntry, TimetableSlot, TimetableTemplate, VisitingLecture
from usermanagement.models import Designation


class MultiCollegeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        OrganizationCollegeSettings.objects.create(og_code="MC", enabled=True)
        cls.home = College.objects.create(og_code="MC", college_code="MC-HOME", college_name="Home")
        cls.host = College.objects.create(og_code="MC", college_code="MC-HOST", college_name="Host")
        cls.external = College.objects.create(og_code="OTHER", college_code="OTHER", college_name="External")
        cls.org = cls.user("organization", 2)
        cls.home_admin = cls.user("home-admin", 3, cls.home)
        cls.host_admin = cls.user("host-admin", 3, cls.host)
        cls.guest = cls.user("lecturer", 5, cls.home)
        cls.host_teacher = cls.user("host-lecturer", 5, cls.host)
        cls.foreign = cls.user("foreign", 5, cls.external, "OTHER")
        org_group = Designation.objects.create(role_code="ORG_ADMIN_PORTAL", role_name="Organization Admin", og_code="MC")
        college_group = Designation.objects.create(role_code="COLLEGE_ADMIN_PORTAL", role_name="College Admin", og_code="MC")
        faculty_group = Designation.objects.create(role_code="FACULTY_PORTAL", role_name="Faculty Portal", og_code="MC")
        dashboard = MenuDetails.objects.create(menu_name="Organization Dashboard", menu_path="/organization/dashboard")
        visiting = MenuDetails.objects.create(menu_name="Guest Lecturers", menu_path="/lms/visiting-lectures")
        Permissions.objects.create(role_id=org_group.pk, menu_id=dashboard.pk)
        for group in (org_group, college_group, faculty_group):
            Permissions.objects.create(role_id=group.pk, menu_id=visiting.pk)

    @classmethod
    def user(cls, name, role, college=None, og="MC"):
        return UserAdmin.objects.create_user(
            username=name, email=f"{name}@example.test", password="Test-campus-381!", role=role,
            user_type=role, og_code=og, college_id=str(college.pk) if college else None,
            faculty_sub_role="TEACHER" if role == 5 else None, status=True,
        )

    def client_for(self, actor, college=None):
        supplied = APIClient()
        token = actor.token
        UserAdminToken.objects.create(user_id=str(actor.pk), authToken=token)
        headers = {"HTTP_AUTHORIZATION": "Bearer " + token}
        if college is not None:
            headers["HTTP_X_COLLEGE_ID"] = str(college.pk)
        supplied.credentials(**headers)
        return supplied

    def test_college_scopes_and_organization_dashboard(self):
        Candidate.objects.create_user(email="home@example.test", og_code="MC", college_id=str(self.home.pk))
        Candidate.objects.create_user(email="host@example.test", og_code="MC", college_id=str(self.host.pk))
        Candidate.objects.create_user(email="foreign@example.test", og_code="OTHER", college_id=str(self.external.pk))
        org = self.client_for(self.org)
        result = org.get("/api/adminauth/organization/colleges")
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual({row["college_name"]: row["student_count"] for row in result.data["data"]}, {"Home": 1, "Host": 1})
        self.assertEqual(self.client_for(self.home_admin).get("/api/adminauth/organization/colleges").status_code, 403)
        self.assertEqual(self.client_for(self.home_admin, self.host).get("/api/adminauth/dashboard-statistics").status_code, 403)
        self.assertEqual(self.client_for(self.org, self.external).get("/api/adminauth/dashboard-statistics").status_code, 403)
        selected = self.client_for(self.org, self.host).get("/api/adminauth/dashboard-statistics")
        self.assertEqual(selected.status_code, 200, selected.data)
        self.assertEqual(selected.data["data"]["student_count"], 1)
        local = self.client_for(self.home_admin).get("/api/adminauth/dashboard-statistics")
        self.assertEqual(local.status_code, 200, local.data)
        self.assertEqual(local.data["data"]["faculty_count"], 1)

    def test_department_creation_uses_selected_college(self):
        route = "/api/master/add-department"
        request = {"department_name": "Computer Science", "department_code": "CS"}
        local = self.client_for(self.home_admin).post(route, request, format="json")
        self.assertEqual(local.status_code, 403, local.data)
        selected = self.client_for(self.org, self.host).post(route, request, format="json")
        self.assertEqual(selected.data["n"], 1, selected.data)
        self.assertEqual(list(Department.objects.values_list("college_id", flat=True)), [str(self.host.pk)])

    def test_menu_groups_and_college_leave_overrides(self):
        designation = Designation.objects.create(role_code="TEACHER", role_name="Teacher", og_code="MC")
        self.guest.designation = designation.id
        self.guest.save(update_fields=["designation"])
        admin_group = Designation.objects.get(role_code="ORG_ADMIN_PORTAL", og_code="MC")
        college_group = Designation.objects.get(role_code="COLLEGE_ADMIN_PORTAL", og_code="MC")
        menu = MenuDetails.objects.create(menu_name="Permissions", menu_path="/user-management/permissions")
        Permissions.objects.create(role_id=admin_group.id, menu_id=menu.id)
        Permissions.objects.create(role_id=college_group.id, menu_id=menu.id)
        self.assertEqual(self.client_for(self.home_admin).post("/api/adminauth/add-permission", {"role_id": admin_group.id, "menu_id": []}, format="json").status_code, 403)

        today = timezone.localdate()
        year = AcademicYear.objects.create(
            academic_year_name="Current", og_code="MC", start_date=today - timedelta(days=30), end_date=today + timedelta(days=30),
        )
        leave = LeaveType.objects.create(og_code="MC", leave_type_name="Casual")
        LeaveTypeAllotment.objects.create(og_code="MC", designation_id=designation.id, academic_year_id=year.id, leave_type_id=leave.id, allowed=5)
        scope = {"designation_id": designation.pk, "academic_year_id": year.pk, "leave_type_id": leave.pk, "allowed": 8}
        response = self.client_for(self.home_admin).post("/api/attendance/add-leave-allotment", scope, format="json")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["n"], 1, response.data)
        from attendance.leave_rules import leave_balances
        self.assertEqual(leave_balances(self.guest, year)[0]["allowed"], 8)
        self.assertEqual(LeaveTypeAllotment.objects.get(college_id=None).allowed, 5)


    def test_admin_boundaries_apply_to_direct_requests_and_menus(self):
        college_group = Designation.objects.get(role_code="COLLEGE_ADMIN_PORTAL", og_code="MC")
        paths = ("/admin/student-admission", "/masters/course", "/user-management/employee-list", "/lms/reports")
        for path in paths:
            menu = MenuDetails.objects.create(menu_name=path, menu_path=path)
            Permissions.objects.create(role_id=college_group.pk, menu_id=menu.pk)
        college = self.client_for(self.home_admin)
        response = college.get("/api/adminauth/my-menu")
        visible = {item["menu_path"] for item in response.data["data"]}
        self.assertFalse(set(paths[:3]) & visible)
        self.assertIn(paths[-1], visible)
        for path in (
            "/api/candidate/admission-list", "/api/adminauth/add-faculty", "/api/master/delete-department",
            "/api/usermanagement/delete-designation", "/api/course/update-subject",
        ):
            with self.subTest(path=path):
                self.assertEqual(college.post(path, {}, format="json").status_code, 403)
        self.assertEqual(college.get("/api/reports/academic/salary").status_code, 403)
        self.assertEqual(college.get("/api/reports/academic/admissions").status_code, 403)
        self.assertEqual(college.get("/api/reports/academic/syllabus").status_code, 200)
        self.assertEqual(college.get("/api/course/electronic-resources").status_code, 200)

    def test_college_master_requires_grant_and_rejects_foreign_faculty(self):
        client = self.client_for(self.org)
        path = f"/api/adminauth/organization/colleges/{self.host.pk}/assignments"
        payload = {"action": "assign_faculty", "faculty_id": str(self.guest.pk), "department_id": None}
        self.assertEqual(client.post(path, payload, format="json").status_code, 403)
        group = Designation.objects.get(role_code="ORG_ADMIN_PORTAL", og_code="MC")
        menu = MenuDetails.objects.create(menu_name="College Master", menu_path="/organization/colleges")
        Permissions.objects.create(role_id=group.pk, menu_id=menu.pk)
        self.assertEqual(client.post(path, {**payload, "faculty_id": str(self.foreign.pk)}, format="json").status_code, 404)
        wrong_department = Department.objects.create(
            og_code="MC", college_id=str(self.home.pk), department_name="Home department",
        )
        self.assertEqual(client.post(path, {**payload, "department_id": wrong_department.pk}, format="json").status_code, 400)
        Department.objects.filter(pk=wrong_department.pk).update(hod_faculty_id=str(self.guest.pk))
        blocked = client.post(path, payload, format="json")
        self.assertEqual(blocked.status_code, 400)
        self.assertIn("department head", str(blocked.data))
        Department.objects.filter(pk=wrong_department.pk).update(hod_faculty_id=None)
        self.assertEqual(client.post(path, payload, format="json").status_code, 200)
        course = Course.objects.create(og_code="MC", course_name="Shared course")
        local_department = Department.objects.create(
            og_code="MC", college_id=str(self.host.pk), department_name="Host department",
        )
        assignment = {"action": "assign_course_department", "course_id": course.pk, "department_id": local_department.pk}
        self.assertEqual(client.post(path, assignment, format="json").status_code, 400)
        self.assertEqual(client.post(path, {"course_ids": [course.pk]}, format="json").status_code, 200)
        self.assertEqual(client.post(path, {**assignment, "department_id": wrong_department.pk}, format="json").status_code, 400)
        self.assertEqual(client.post(path, assignment, format="json").status_code, 200)
        self.assertEqual(CollegeCourses.objects.get(course_id=course.pk, college_id=str(self.host.pk)).department_id,
                         local_department.pk)
        self.guest.refresh_from_db()
        self.assertEqual(self.guest.college_id, str(self.host.pk))

    def test_master_deletion_explains_references_in_another_college(self):
        subject = Subject.objects.create(og_code="MC", subject_name="Algorithms")
        mapping = CourseSubjects.objects.create(
            og_code="MC", college_id=str(self.host.pk), course_id=1, subject_id=subject.pk,
        )
        client = self.client_for(self.org, self.home)
        path = "/api/course/delete-subject"
        blocked = client.post(path, {"subject_id": subject.pk}, format="json")
        self.assertEqual(blocked.data["n"], 0, blocked.data)
        self.assertIn({"location": "Course subject mappings", "count": 1}, blocked.data["data"])
        subject.refresh_from_db()
        self.assertTrue(subject.isActive)
        CourseSubjects.objects.filter(pk=mapping.pk).update(isActive=False)
        self.assertEqual(client.post(path, {"subject_id": subject.pk}, format="json").data["n"], 1)
        group = Designation.objects.get(role_code="ORG_ADMIN_PORTAL", og_code="MC")
        reserved = client.post("/api/usermanagement/delete-designation", {"id": group.pk}, format="json")
        self.assertEqual(reserved.data["n"], 0)
        self.assertIn("built-in", reserved.data["msg"])

    def test_hod_permissions_and_timetable_are_department_scoped(self):
        computing = Department.objects.create(og_code="MC", college_id=str(self.home.pk), department_name="Computing")
        science = Department.objects.create(og_code="MC", college_id=str(self.home.pk), department_name="Science")
        self.guest.department_id = computing.pk
        self.guest.faculty_sub_role = "HOD"
        self.guest.save(update_fields=["department_id", "faculty_sub_role"])
        teacher = self.user("science-teacher", 5, self.home)
        teacher.department_id = science.pk
        teacher.save(update_fields=["department_id"])
        grants = Designation.objects.create(role_code="HOD_PORTAL", role_name="HOD", og_code="MC")
        for path in ("/lms/lecture-time-table", "/lms/staff-allocations", "/admin/lecture-register"):
            item = MenuDetails.objects.create(menu_name=path, menu_path=path)
            Permissions.objects.create(role_id=grants.pk, menu_id=item.pk)
        client = self.client_for(self.guest)
        regular = self.client_for(teacher)
        route = "/api/course/get-department-staff-list"
        result = client.post(route, {}, format="json")
        self.assertEqual(result.data["n"], 1, result.data)
        self.assertEqual({row["id"] for row in result.data["data"]}, {str(self.guest.pk)})
        self.assertNotIn("password", result.data["data"][0])
        self.assertEqual(regular.post(route, {}, format="json").status_code, 403)
        own = Course.objects.create(og_code="MC", course_name="Own department", department_id=computing.pk)
        other = Course.objects.create(og_code="MC", course_name="Other department", department_id=science.pk)
        templates = []
        for course in (own, other):
            templates.append(TimetableTemplate.objects.create(
                og_code="MC", college_id=str(self.home.pk), template_name=course.course_name,
                academic_year_id=1, course_id=course.pk, class_group_id=1, semester_id=1, created_by=str(self.home_admin.pk),
            ))
        detail = "/api/schedule/template-details"
        self.assertEqual(client.post(detail, {"template_id": templates[0].pk}, format="json").data["n"], 1)
        self.assertEqual(client.post(detail, {"template_id": templates[1].pk}, format="json").data["n"], 0)
        CollegeCourses.objects.create(
            og_code="MC", college_id=str(self.home.pk), course_id=other.pk, department_id=computing.pk,
        )
        self.assertEqual(client.post(detail, {"template_id": templates[1].pk}, format="json").data["n"], 1)

    def test_student_admission_rejects_an_existing_sign_in_at_another_college(self):
        Candidate.objects.create_user(email="student-home@example.test", og_code="MC", college_id=str(self.home.pk))
        selected = self.client_for(self.org, self.host)
        response = selected.post("/api/candidate/add-admission", {
            "first_name": "Student", "email": "STUDENT-HOME@example.test", "course_id": 1,
            "mobilenumber": "9888888888",
        }, format="json")
        self.assertEqual(response.data["n"], 0)
        self.assertIn("Email already exists", response.data["msg"])

    def test_guest_override_conflicts_timetable_and_host_register(self):
        day = timezone.localdate()
        course = Course.objects.create(og_code="MC", course_name="Computing")
        subject = Subject.objects.create(og_code="MC", subject_name="Programming")
        semester = Semester.objects.create(semester_name="Semester I", semester_number=1)
        group = ClassGroup.objects.create(og_code="MC", college_id=str(self.host.pk), class_name="First year", semester_ids=[semester.pk])
        template = TimetableTemplate.objects.create(
            og_code="MC", college_id=str(self.host.pk), template_name="Host timetable",
            academic_year_id=1, course_id=course.pk, class_group_id=group.pk, semester_id=semester.pk, created_by=str(self.host_admin.pk),
        )
        slot = TimetableSlot.objects.create(
            og_code="MC", college_id=str(self.host.pk), timetable_template_id=template.pk, day_of_week=day.weekday(),
            period_number=1, start_time="09:00", end_time="10:00", faculty_id=str(self.host_teacher.pk), subject_id=str(subject.pk),
        )
        student = Candidate.objects.create_user(email="guest-lecture-student@example.test", og_code="MC", college_id=str(self.host.pk))
        StudentSubjectAllocation.objects.create(
            og_code="MC", college_id=str(self.host.pk), student_id=str(student.pk), subject_id=subject.pk,
            course_id=course.pk, academic_year_id=1, semester_id=semester.pk, class_id=group.pk,
        )
        path = "/api/schedule/visiting-lectures"
        request = {"host_college_id": self.host.pk, "slot_id": slot.pk, "lecture_date": day.isoformat(), "faculty_id": str(self.guest.pk)}
        host = self.client_for(self.host_admin)
        home = self.client_for(self.home_admin)
        guest = self.client_for(self.guest)
        org = self.client_for(self.org)
        self.assertEqual(home.post(path, request, format="json").status_code, 403)
        self.assertEqual(host.post(path, {**request, "faculty_id": str(self.foreign.pk)}, format="json").status_code, 400)
        home_template = TimetableTemplate.objects.create(
            og_code="MC", college_id=str(self.home.pk), template_name="Home timetable",
            academic_year_id=1, course_id=course.pk, class_group_id=group.pk, semester_id=semester.pk, created_by=str(self.home_admin.pk),
        )
        overlap = TimetableSlot.objects.create(
            og_code="MC", college_id=str(self.home.pk), timetable_template_id=home_template.pk, day_of_week=day.weekday(),
            period_number=1, start_time="09:30", end_time="10:30", faculty_id=str(self.guest.pk), subject_id=str(subject.pk),
        )
        self.assertEqual(host.post(path, request, format="json").status_code, 400)
        overlap.isActive = False
        overlap.save(update_fields=["isActive"])
        self.assertEqual(host.post(path, request, format="json").status_code, 201)
        row = VisitingLecture.objects.get()
        self.assertEqual(guest.post(path, {"id": row.pk, "action": "accept"}, format="json").status_code, 403)
        self.assertEqual(org.post(path, {"id": row.pk, "action": "override_home"}, format="json").status_code, 400)
        self.assertEqual(org.post(path, {"id": row.pk, "action": "override_home", "reason": "Home admin on approved leave"}, format="json").status_code, 200)
        self.assertEqual(guest.post(path, {"id": row.pk, "action": "accept"}, format="json").status_code, 200)
        timetable = guest.get("/api/schedule/my-timetable", {"date": day.isoformat()})
        self.assertEqual(timetable.status_code, 200, timetable.data)
        self.assertEqual(timetable.data["data"][0]["host_college"], "Host")
        template_view = host.post("/api/schedule/template-details", {"template_id": template.id}, format="json")
        self.assertEqual(template_view.data["data"]["slots"][0]["lectures"][0]["next_guest"]["date"], day.isoformat())
        row.refresh_from_db()
        self.assertEqual(row.override_reason, "Home admin on approved leave")
        register = f"{path}/{row.id}/register"
        self.assertEqual(home.get(register).status_code, 403)
        self.assertEqual(guest.post(register, {"teaching_method": "Practice", "attendance": {}}, format="json").status_code, 400)
        self.assertEqual(guest.post(register, {"teaching_method": "Practice", "attendance": {str(student.pk): False}}, format="json").status_code, 200)
        self.assertEqual(LectureEntry.objects.get(timetable_slot_id=slot.id).college_id, str(self.host.pk))
        self.assertFalse(CandidateAttendance.objects.get(candidate_id=str(student.id)).absent)
