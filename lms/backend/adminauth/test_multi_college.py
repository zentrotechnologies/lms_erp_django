from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from adminauth.models import CollegeCourses, MenuDetails, Permissions, UserAdmin, UserAdminToken
from attendance.models import CandidateAttendance, LeaveType, LeaveTypeAllotment
from candidate.models import Candidate
from course.models import Course, CourseClass, CourseSubjects, StudentSubjectAllocation, Subject
from master.models import AcademicYear, CampusMasterAssignment, ClassGroup, College, Department, OrganizationCollegeSettings, Semester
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

    def test_org_admin_own_punch_survives_switching_college_workspace(self):
        path = "/api/attendance/staff-punch"
        home = self.client_for(self.org, self.home)
        host = self.client_for(self.org, self.host)
        combined = self.client_for(self.org)
        coords = {"latitude": 18.6, "longitude": 73.8}
        first = home.post(path, {"action": "check_in", "location": coords}, format="json")
        self.assertEqual(first.status_code, 200, first.data)
        self.assertEqual(host.get(path).data["today_record"]["check_in"], first.data["data"]["check_in"])
        self.assertEqual(combined.get(path).data["today_record"]["check_in"], first.data["data"]["check_in"])
        duplicate = host.post(path, {"action": "check_in", "location": coords}, format="json")
        self.assertEqual(duplicate.status_code, 400, duplicate.data)
        finished = combined.post(path, {"action": "check_out", "location": coords}, format="json")
        self.assertEqual(finished.status_code, 200, finished.data)
        self.assertIsNotNone(home.get(path).data["today_record"]["check_out"])

    def test_leave_review_notification_goes_to_organization_and_home_college_admins(self):
        menu = MenuDetails.objects.create(menu_path="/admin/leave-management", menu_name="Leave Management")
        for group in Designation.objects.filter(og_code="MC", role_code__in=("ORG_ADMIN_PORTAL", "COLLEGE_ADMIN_PORTAL")):
            Permissions.objects.create(role_id=group.pk, menu_id=menu.pk)
        teacher = self.client_for(self.guest)
        today = timezone.localdate()
        AcademicYear.objects.create(
            og_code="MC", academic_year_name="Current year",
            start_date=today - timedelta(days=30), end_date=today + timedelta(days=30),
        )
        LeaveType.objects.create(og_code="MC", leave_type_name="Paid Leave", is_paid=False)
        leave = teacher.post("/api/attendance/apply-leave", {
            "start_date": today.isoformat(), "end_date": today.isoformat(), "reason": "Personal work",
            "leave_type": "Paid Leave",
        }, format="json")
        self.assertEqual(leave.data["n"], 1, leave.data)

        inbox = "/api/adminauth/notifications"
        self.assertEqual(self.client_for(self.host_admin).get(inbox).data["unread_count"], 0)
        self.assertEqual(self.client_for(self.home_admin).get(inbox).data["unread_count"], 1)
        row = self.client_for(self.org, self.host).get(inbox).data["data"][0]
        self.assertEqual((row["destination"], row["college_id"]), ("leave_review", str(self.home.pk)))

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
        leave = LeaveType.objects.create(og_code="MC", leave_type_name="Annual")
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
        self.assertNotIn(paths[0], visible)
        self.assertTrue(set(paths[1:3]).issubset(visible))
        self.assertIn(paths[-1], visible)
        for path in (
            "/api/candidate/admission-list", "/api/master/delete-department",
            "/api/usermanagement/delete-designation", "/api/course/update-subject",
        ):
            with self.subTest(path=path):
                self.assertEqual(college.post(path, {}, format="json").status_code, 403)
        self.assertEqual(college.get("/api/reports/academic/salary").status_code, 403)
        self.assertEqual(college.get("/api/reports/academic/admissions").status_code, 200)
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
        home_path = f"/api/adminauth/organization/colleges/{self.home.pk}/assignments"
        self.assertEqual(client.post(home_path, {"course_ids": [course.pk]}, format="json").status_code, 200)
        host_options = client.get(path).data["data"]
        self.assertIn(course.pk, [item["id"] for item in host_options["courses"]])
        self.assertNotIn(course.pk, host_options["assigned"])
        org_at_host = self.client_for(self.org, self.host)
        catalog = org_at_host.post("/api/course/college-course-list", {"catalog": True}, format="json")
        self.assertIn(course.pk, [item["id"] for item in catalog.data["data"]])
        host_courses = self.client_for(self.host_admin).post("/api/course/college-course-list", {}, format="json")
        self.assertNotIn(course.pk, [item["id"] for item in host_courses.data["data"]])
        local_department = Department.objects.create(
            og_code="MC", college_id=str(self.host.pk), department_name="Host department",
        )
        assignment = {"action": "assign_course_department", "course_id": course.pk, "department_id": local_department.pk}
        self.assertEqual(client.post(path, assignment, format="json").status_code, 400)
        self.assertEqual(client.post(path, {"course_ids": [course.pk]}, format="json").status_code, 200)
        self.assertEqual(client.post(path, {**assignment, "department_id": wrong_department.pk}, format="json").status_code, 400)
        self.assertEqual(client.post(path, assignment, format="json").status_code, 200)
        self.assertEqual(client.get(home_path).data["data"]["assigned"], [course.pk])
        self.assertEqual(CollegeCourses.objects.get(course_id=course.pk, college_id=str(self.host.pk)).department_id,
                         local_department.pk)
        self.guest.refresh_from_db()
        self.assertEqual(self.guest.college_id, str(self.host.pk))

    def test_admission_options_after_mapping_an_existing_course_to_a_new_college(self):
        org_group = Designation.objects.get(role_code="ORG_ADMIN_PORTAL", og_code="MC")
        menu = MenuDetails.objects.create(menu_name="College Master", menu_path="/organization/colleges")
        Permissions.objects.create(role_id=org_group.pk, menu_id=menu.pk)
        org = self.client_for(self.org)
        assignments = f"/api/adminauth/organization/colleges/{self.host.pk}/assignments"
        mappings = f"/api/adminauth/organization/colleges/{self.host.pk}/masters"
        catalog = "/api/adminauth/organization/master-catalog"
        headers = {"HTTP_X_COLLEGE_ID": str(self.host.pk)}
        course = Course.objects.create(og_code="MC", course_name="Shared computing")
        obsolete = Course.objects.create(og_code="MC", course_name="Retired course", isActive=False)
        retired_link = CollegeCourses.objects.create(
            og_code="MC", college_id=str(self.host.pk), course_id=obsolete.pk,
        )
        CollegeCourses.objects.create(og_code="MC", college_id=str(self.home.pk), course_id=course.pk)
        semester = Semester.objects.create(semester_number=1, semester_name="Semester I")
        home_class = ClassGroup.objects.create(
            og_code="MC", college_id=str(self.home.pk), class_name="First Year", semester_ids=[semester.pk],
        )
        ClassGroup.objects.create(og_code="OTHER", college_id=str(self.external.pk), class_name="Foreign class")
        CourseClass.objects.create(
            og_code="MC", college_id=str(self.home.pk), course_id=course.pk, class_id=home_class.pk,
        )

        self.assertEqual(org.get(assignments).data["data"]["assigned"], [])
        invalid = org.post(assignments, {"course_ids": [None]}, format="json")
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("Select valid courses", str(invalid.data["msg"]))
        missing = org.post("/api/course/college-course-list", {}, format="json", **headers)
        self.assertEqual(missing.data["data"], [])
        saved = org.post(assignments, {"course_ids": [course.pk]}, format="json")
        self.assertEqual(saved.status_code, 200, saved.data)
        retired_link.refresh_from_db()
        self.assertTrue(retired_link.isActive)

        existing = org.get(catalog).data["existing_classes"]
        self.assertEqual([item["id"] for item in existing], [home_class.pk])
        shared = org.post(catalog, {
            "kind": "class", "name": "First Year", "code": "FY", "semester_ids": [semester.pk],
        }, format="json")
        self.assertEqual(shared.status_code, 201, shared.data)
        self.assertEqual(org.post(mappings, {"kind": "semester", "shared_id": semester.pk}, format="json").status_code, 200)
        linked = org.post(mappings, {
            "kind": "class", "shared_id": shared.data["data"]["id"], "course_id": course.pk, "confirmed": True,
        }, format="json")
        self.assertEqual(linked.status_code, 200, linked.data)
        new_class_id = linked.data["data"]["local_id"]
        self.assertNotEqual(home_class.pk, new_class_id)
        courses = org.post("/api/course/college-course-list", {}, format="json", **headers)
        self.assertEqual([row["id"] for row in courses.data["data"]], [course.pk])
        classes = org.post("/api/course/get-course-classes", {"course_id": course.pk}, format="json", **headers)
        self.assertEqual([row["id"] for row in classes.data["data"]], [new_class_id])
        semesters = org.post("/api/course/get-class-semesters", {"class_id": new_class_id}, format="json", **headers)
        self.assertEqual([row["id"] for row in semesters.data["data"]], [semester.pk])
        self.assertTrue(CourseClass.objects.filter(class_id=home_class.pk, isActive=True).exists())

    def test_shared_masters_are_reviewed_and_preserve_local_ids(self):
        org_group = Designation.objects.get(role_code="ORG_ADMIN_PORTAL", og_code="MC")
        menu = MenuDetails.objects.create(menu_name="College Master", menu_path="/organization/colleges")
        Permissions.objects.create(role_id=org_group.pk, menu_id=menu.pk)
        org = self.client_for(self.org)
        college_admin = self.client_for(self.home_admin)
        catalog = "/api/adminauth/organization/master-catalog"
        mapping = f"/api/adminauth/organization/colleges/{self.home.pk}/masters"
        semester = Semester.objects.create(semester_number=1, semester_name="Semester I")
        actual = ClassGroup.objects.create(og_code="MC", college_id=str(self.home.pk), class_name="First Year",
                                           division="A", semester_ids=[semester.pk])
        other = ClassGroup.objects.create(og_code="MC", college_id=str(self.host.pk), class_name="First Year",
                                          division="A", semester_ids=[semester.pk])
        term = org.post(catalog, {"kind": "class", "name": "First Year", "code": "FY", "semester_ids": [semester.pk]}, format="json")
        self.assertEqual(term.status_code, 201, term.data)
        shared_id = term.data["data"]["id"]
        self.assertEqual(college_admin.get("/api/adminauth/shared-master-catalog").data["data"]["class"][0]["id"], shared_id)
        self.assertEqual(college_admin.post(catalog, {}, format="json").status_code, 403)
        self.assertEqual(college_admin.post(mapping, {}, format="json").status_code, 403)
        pending = org.get(mapping).data["data"]
        self.assertEqual([row["id"] for row in pending["local"]["class"]], [actual.pk])
        self.assertEqual(pending["assignments"], [])
        data = {"kind": "class", "shared_id": shared_id, "local_id": actual.pk}
        self.assertEqual(org.post(mapping, data, format="json").status_code, 400)
        foreign = org.post(mapping, {**data, "local_id": other.pk, "confirmed": True}, format="json")
        self.assertEqual(foreign.status_code, 400)
        saved = org.post(mapping, {**data, "confirmed": True}, format="json")
        self.assertEqual(saved.data["data"]["local_id"], actual.pk)
        actual.refresh_from_db()
        self.assertEqual((actual.class_name, actual.division), ("First Year", "A"))
        self.assertEqual(ClassGroup.objects.count(), 2)
        self.assertEqual(CampusMasterAssignment.objects.get(kind="class", isActive=True).local_id, actual.pk)
        course = Course.objects.create(og_code="MC", course_name="Example")
        CollegeCourses.objects.create(og_code="MC", college_id=str(self.home.pk), course_id=course.pk)
        created = org.post(mapping, {
            **data, "local_id": None, "division": "B", "capacity": 48, "course_id": course.pk, "confirmed": True,
        }, format="json")
        self.assertEqual(created.status_code, 200, created.data)
        local = ClassGroup.objects.get(pk=created.data["data"]["local_id"])
        self.assertEqual((local.division, local.capacity), ("B", 48))
        self.assertEqual(CourseClass.objects.get(class_id=local.pk, course_id=course.pk).max_enrollment, 48)
        self.assertEqual(org.delete(f"{mapping}?kind=class&local_id={actual.pk}").status_code, 200)
        self.assertTrue(ClassGroup.objects.filter(pk=actual.pk, isActive=True).exists())

        first = AcademicYear.objects.create(og_code="MC", academic_year_name="Current year", is_current=True)
        earlier = AcademicYear.objects.create(og_code="MC", academic_year_name="Previous year")
        self.assertEqual(org.post(mapping, {"kind": "academic-year", "shared_id": first.pk}, format="json").status_code, 200)
        years = college_admin.post("/api/master/academic-year-list", {"is_active": "active"}, format="json")
        self.assertEqual([row["id"] for row in years.data["data"]], [first.pk])
        history = college_admin.post("/api/master/academic-year-list", {"is_active": "all"}, format="json")
        self.assertIn(earlier.pk, [row["id"] for row in history.data["data"]])
        self.assertEqual(org.post(mapping, {"kind": "semester", "shared_id": semester.pk}, format="json").status_code, 200)
        selected = {"HTTP_X_COLLEGE_ID": str(self.home.pk)}
        classes = org.post("/api/course/get-course-classes", {"course_id": course.pk}, format="json", **selected)
        self.assertEqual([row["id"] for row in classes.data["data"]], [local.pk])
        semester_options = org.post("/api/course/get-class-semesters", {"class_id": local.pk}, format="json", **selected)
        self.assertEqual([row["id"] for row in semester_options.data["data"]], [semester.pk])

        department = Department.objects.create(og_code="MC", college_id=str(self.home.pk), department_name="Science")
        shared_department = org.post(catalog, {"kind": "department", "name": "Science", "code": "SCI"}, format="json")
        self.assertEqual(shared_department.status_code, 201, shared_department.data)
        linked = org.post(mapping, {
            "kind": "department", "shared_id": shared_department.data["data"]["id"],
            "local_id": department.pk, "confirmed": True,
        }, format="json")
        self.assertEqual(linked.data["data"]["local_id"], department.pk)
        self.assertEqual(Department.objects.count(), 1)

    def test_all_colleges_employee_directory_and_college_filter(self):
        unassigned = self.user("central-office", 5)
        UserAdmin.objects.filter(pk=self.host_teacher.pk).update(user_type=None)
        client = self.client_for(self.org)
        path = "/api/adminauth/faculty-list?include_salary=1"
        def directory(**headers):
            response = client.get(path, **headers)
            self.assertEqual(response.status_code, 200, response.data)
            return {row["id"]: row["college_name"] for row in response.data["data"]}
        home = {str(self.home_admin.pk): "Home", str(self.guest.pk): "Home"}
        host = {str(self.host_admin.pk): "Host", str(self.host_teacher.pk): "Host"}
        self.assertEqual(directory(HTTP_X_COLLEGE_ID=str(self.home.pk)), home)
        self.assertEqual(directory(), {**home, **host, str(unassigned.pk): None})
        self.assertEqual(directory(HTTP_X_COLLEGE_ID=str(self.host.pk)), host)
        self.assertNotIn(str(self.foreign.pk), directory())

    def test_organization_hr_login_and_leave_scope(self):
        from adminauth.models import MainRoles, PortalNotification
        from attendance.models import LeaveApplication
        from attendance.leave_notifications import notify_leave_office
        from django.core import mail
        MainRoles.objects.create(id=5, name="Faculty")
        designation = Designation.objects.create(og_code="MC", role_code="HR", role_name="HR")
        menu = MenuDetails.objects.create(menu_path="/admin/leave-management", menu_name="Leave Management")
        Permissions.objects.create(role_id=designation.pk, menu_id=menu.pk)
        data = {"first_name": "Office", "last_name": "Employee", "email": "office-hr@example.test",
                "mobilenumber": "9876543210", "employee_code": "ORG-HR-1", "languages": [],
                "new_password": "Staff-Campus!4821", "designation": designation.pk, "organization_hr": True}
        add = "/api/adminauth/add-faculty"
        self.assertEqual(self.client_for(self.home_admin).post(add, data, format="json").status_code, 403)
        org = self.client_for(self.org)
        result = org.post(add, data, format="json")
        self.assertEqual(result.data["n"], 1, result.data)
        hr = UserAdmin.objects.get(email=data["email"])
        self.assertIsNone(hr.college_id)
        self.assertIsNone(hr.department_id)
        login = APIClient().post("/api/adminauth/login", {
            "username": hr.email, "password": data["new_password"], "role": 5, "account_type": "HR",
        }, format="json")
        self.assertTrue(login.data["data"]["organization_hr"])
        self.assertIn("/admin/leave-management", [entry["menu_path"] for entry in login.data["menuItems"]])
        client = self.client_for(hr)
        options = client.get("/api/adminauth/organization/college-options")
        self.assertEqual({row["id"] for row in options.data["data"]}, {self.home.pk, self.host.pk})
        for user in (self.guest, self.host_teacher, self.foreign):
            leave = LeaveApplication.objects.create(og_code=user.og_code, college_id=user.college_id,
                applicant_id=str(user.pk), leave_type="Casual Leave", start_date=timezone.localdate(),
                end_date=timezone.localdate(), number_of_days=1)
            with self.captureOnCommitCallbacks(execute=True):
                notify_leave_office(leave)
        self.assertEqual(PortalNotification.objects.filter(recipient_id=hr.pk).count(), 2)
        self.assertEqual(sum(hr.email in msg.bcc for msg in mail.outbox), 2)
        path = "/api/attendance/leave-list"
        result = client.post(path, {}, format="json")
        self.assertEqual({row["college_name"] for row in result.data["data"]}, {"Home", "Host"})
        self.assertTrue(all(not row["review_stages"] for row in result.data["data"]))
        self.assertEqual(client.post("/api/attendance/review-leave", {}, format="json").status_code, 403)
        self.assertEqual(client.get("/api/adminauth/organization/colleges").status_code, 403)
        filtered = self.client_for(hr, self.host).post(path, {}, format="json")
        self.assertEqual([row["college_name"] for row in filtered.data["data"]], ["Host"])
        self.assertEqual(self.client_for(hr, self.external).post(path, {}, format="json").status_code, 403)

    def test_org_admin_hr_employee_requires_selected_college(self):
        hr = Designation.objects.create(og_code="MC", role_code="HR", role_name="HR")
        department = Department.objects.create(og_code="MC", college_id=str(self.home.pk), department_name="Office")
        payload = {"first_name": "HR", "last_name": "Employee", "email": "hr-employee@example.test",
                   "mobilenumber": "9876543210", "employee_code": "HR-1", "languages": [],
                   "new_password": "Staff-Campus!4821", "department_id": department.pk, "designation": hr.pk}
        path = "/api/adminauth/add-faculty"
        org = self.client_for(self.org)
        missing = org.post(path, payload, format="json")
        self.assertEqual(missing.status_code, 400, missing.data)
        self.assertIn("college", missing.data["msg"])
        wrong = self.client_for(self.org, self.host).post(path, payload, format="json")
        self.assertEqual(wrong.status_code, 400, wrong.data)
        selected = self.client_for(self.org, self.home)
        created = selected.post(path, payload, format="json")
        self.assertEqual(created.data["n"], 1, created.data)
        employee = UserAdmin.objects.get(email=payload["email"])
        self.assertEqual(employee.college_id, str(self.home.pk))
        self.assertEqual(employee.faculty_sub_role, "STAFF")
        payload.pop("new_password")
        updated = selected.post("/api/adminauth/update-faculty", {
            **payload, "facultyid": str(employee.pk), "last_name": "Updated",
        }, format="json")
        self.assertEqual(updated.data["n"], 1, updated.data)
        employee.refresh_from_db()
        self.assertEqual(employee.last_name, "Updated")
        self.assertEqual(employee.college_id, str(self.home.pk))
        promote = {**payload, "facultyid": str(employee.pk), "organization_hr": True}
        path = "/api/adminauth/update-faculty"
        self.assertEqual(self.client_for(self.home_admin).post(path, promote, format="json").status_code, 403)
        promoted = selected.post(path, promote, format="json")
        self.assertEqual(promoted.data["n"], 1, promoted.data)
        employee.refresh_from_db()
        self.assertEqual(employee.role_code, "ORG_HR")
        self.assertIsNone(employee.college_id)
        self.assertIsNone(employee.department_id)
        listed = self.client_for(self.org).get("/api/adminauth/faculty-list")
        self.assertTrue(next(row for row in listed.data["data"] if row["id"] == str(employee.pk))["organization_hr"])
        self.assertEqual(self.client_for(employee).get("/api/adminauth/organization/college-options").status_code, 200)

    def test_college_admin_manages_own_employees_and_keeps_salary_org_only(self):
        client = self.client_for(self.home_admin)
        employees = client.get("/api/adminauth/faculty-list?include_salary=1")
        self.assertEqual([row["id"] for row in employees.data["data"]], [str(self.guest.pk)])
        self.assertNotIn("monthly_salary", employees.data["data"][0])
        staff = self.client_for(self.guest)
        self.assertEqual(staff.get("/api/adminauth/faculty-list").status_code, 403)
        payload = {"first_name": "New", "last_name": "Employee", "email": "new-employee@example.test",
                   "mobilenumber": "9876543210", "employee_code": "EMP-1", "languages": []}
        created = client.post("/api/adminauth/add-faculty", payload, format="json")
        self.assertEqual(created.data["n"], 1, created.data)
        employee = UserAdmin.objects.get(pk=created.data["data"]["id"])
        self.assertEqual((employee.role, employee.college_id), (5, str(self.home.pk)))
        update = client.post("/api/adminauth/update-faculty", {
            **payload, "facultyid": str(employee.pk), "last_name": "Updated",
        }, format="json")
        self.assertEqual(update.data["n"], 1, update.data)
        self.assertEqual(client.post("/api/adminauth/update-faculty", {
            **payload, "facultyid": str(employee.pk), "monthly_salary": "50000",
        }, format="json").data["n"], 0)
        for protected in (self.foreign, self.host_teacher, self.home_admin):
            result = client.post("/api/adminauth/delete-faculty", {"facultyid": str(protected.pk)}, format="json")
            self.assertEqual(result.data["n"], 0)
        deleted = client.post("/api/adminauth/delete-faculty", {"facultyid": str(employee.pk)}, format="json")
        self.assertEqual(deleted.data["n"], 1, deleted.data)
        employee.refresh_from_db()
        self.assertFalse(employee.isActive)

    def test_org_updates_shared_course_and_removes_unused_class_from_all_colleges(self):
        course = Course.objects.create(og_code="MC", course_name="Computing", course_code="CS")
        group = ClassGroup.objects.create(og_code="MC", college_id=str(self.home.pk), class_name="First Year")
        unused = ClassGroup.objects.create(og_code="MC", college_id=str(self.host.pk), class_name="Unused")
        link = CourseClass.objects.create(og_code="MC", college_id=str(self.home.pk), course_id=course.pk, class_id=group.pk)
        client = self.client_for(self.org)
        result = client.post("/api/course/update-course", {
            "courseid": course.pk, "course_name": "Computer Science", "class_list": [], "subject_list": [],
        }, format="json")
        self.assertEqual(result.data["n"], 1, result.data)
        course.refresh_from_db()
        link.refresh_from_db()
        self.assertEqual((course.course_name, course.course_code), ("Computer Science", "CS"))
        self.assertTrue(link.isActive)
        endpoint = "/api/master/delete-classgroup"
        blocked = client.post(endpoint, {"id": group.pk}, format="json")
        self.assertIn("Course class mappings", blocked.data["msg"])
        self.assertEqual(self.client_for(self.host_admin).post(endpoint, {"id": unused.pk}, format="json").status_code, 403)
        deleted = client.post(endpoint, {"id": unused.pk}, format="json")
        self.assertEqual(deleted.data["n"], 1, deleted.data)
        unused.refresh_from_db()
        self.assertFalse(unused.isActive)
        self.assertEqual(unused.college_id, str(self.host.pk))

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

    def test_college_admin_sees_department_faculty_in_course_allocation(self):
        department = Department.objects.create(
            og_code="MC", college_id=str(self.home.pk), department_name="Computing",
        )
        other_department = Department.objects.create(
            og_code="MC", college_id=str(self.home.pk), department_name="Science",
        )
        faculty = self.user("computing-teacher", 5, self.home)
        faculty.department_id = department.pk
        faculty.save(update_fields=["department_id"])
        UserAdmin.objects.filter(pk=self.guest.pk).update(department_id=other_department.pk)
        UserAdmin.objects.filter(pk=self.host_teacher.pk).update(department_id=department.pk)
        UserAdmin.objects.filter(pk=self.home_admin.pk).update(department_id=department.pk)
        client = self.client_for(self.home_admin)

        employees = client.get("/api/adminauth/faculty-list")
        self.assertIn(str(faculty.pk), [row["id"] for row in employees.data["data"]])
        route = "/api/course/get-department-staff-list?page_size=10"
        filtered = client.post(route, {"department_id": department.pk}, format="json")
        self.assertEqual(filtered.status_code, 200, filtered.data)
        self.assertEqual(filtered.data["count"], 1)
        self.assertEqual([row["id"] for row in filtered.data["data"]], [str(faculty.pk)])
        UserAdmin.objects.filter(pk=faculty.pk).update(user_type=None)
        all_staff = client.post(route, {}, format="json")
        self.assertEqual({row["id"] for row in all_staff.data["data"]}, {str(faculty.pk), str(self.guest.pk)})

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
        UserAdmin.objects.filter(pk=self.guest.pk).update(faculty_sub_role=None, work_category="Teaching")
        roster = host.get(path).data["data"]
        self.assertEqual(roster["colleges"], [{"id": str(self.host.pk), "name": self.host.college_name}])
        self.assertIn(str(self.guest.pk), {row["id"] for row in roster["faculty"]})
        self.assertNotIn(str(self.foreign.pk), {row["id"] for row in roster["faculty"]})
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
