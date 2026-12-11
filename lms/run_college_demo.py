'''Create a disposable local demo and optionally launch its API on loopback.'''
import argparse
import os
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

PASSWORD = "Campus-Demo!2048"


def seed():
    from django.utils import timezone
    from adminauth.models import CollegeCourses, MainRoles, MenuDetails, Permissions, UserAdmin
    from candidate.models import AdmissionApplication, Candidate
    from course.models import Course, CourseClass, CourseSubjects, FacultyCourseAllocation, Subject
    from master.models import AcademicYear, ClassGroup, College, Department, OrganizationCollegeSettings, Semester
    from usermanagement.models import Designation

    org = "DEMO"
    OrganizationCollegeSettings.objects.create(og_code=org, enabled=True)
    for role, name in {1: "Admin", 2: "Organization Admin", 3: "College Admin", 5: "Faculty", 6: "Student"}.items():
        MainRoles.objects.create(pk=role, name=name)
    common = ("/admin/lecture-register", "/admin/leave-management", "/lms/reports",
              "/lms/available-courses", "/my-links/student-feedback", "/e-resources",
              "/user-management/staff-attendance", "/my-links/profile", "/lms/staff-lecture-report")
    faculty = ("/lms/my-timetable", "/lms/lesson-plan", "/lms/new-lecture", "/lms/lecture-register",
               "/my-links/staff-attendance", "/my-links/leave-application", "/my-links/profile")
    groups = {
        "ORG_ADMIN_PORTAL": common + ("/organization/dashboard", "/organization/colleges", "/organization/salary-slips",
                                      "/admin/student-admission", "/masters/subject", "/masters/course",
                                      "/user-management/permissions", "/user-management/employee-list"),
        "COLLEGE_ADMIN_PORTAL": common,
        "HOD_PORTAL": ("/admin/leave-management", "/admin/lecture-register", "/lms/reports", "/lms/staff-lecture-report"),
        "FACULTY_PORTAL": faculty,
        "STUDENT_PORTAL": ("/lms/my-timetable", "/student/attendance-report", "/my-links/profile",
                           "/my-links/student-feedback", "/lms/material-library", "/e-resources"),
    }
    menus = {
        path: MenuDetails.objects.create(menu_path=path, menu_name=path.rsplit("/", 1)[-1].replace("-", " ").title())
        for path in sorted({path for paths in groups.values() for path in paths})
    }
    for code, paths in groups.items():
        group = Designation.objects.create(og_code=org, role_code=code, role_name=code.replace("_", " ").title())
        Permissions.objects.bulk_create([Permissions(role_id=group.pk, menu_id=menus[path].pk) for path in paths])

    def staff(account, name, role, college=None, **extra):
        email = f"{account}@example.test"
        return UserAdmin.objects.create_user(
            email=email, username=email, password=PASSWORD, name=name, first_name=name, role=role, user_type=role,
            og_code=org, college_id=str(college.pk) if college else None, status=True, **extra,
        )

    staff("org", "Demo Organization", 2)
    today = timezone.localdate()
    academic_year = AcademicYear.objects.create(
        og_code=org, academic_year_name="Demo current year", is_current=True,
        start_date=today - timedelta(days=120), end_date=today + timedelta(days=245),
    )
    semester = Semester.objects.create(semester_name="Semester I", semester_number=1)
    for index, (campus, course_name, count) in enumerate((("North", "Computer Science", 3), ("South", "Business Studies", 2)), 1):
        college = College.objects.create(og_code=org, college_code=f"DEMO-{index}", college_name=f"Demo {campus} College")
        staff(f"college{index}", f"{campus} College Admin", 3, college)
        owned = {"college_id": str(college.pk), "og_code": org}
        department = Department.objects.create(**owned, department_name=course_name)
        group = ClassGroup.objects.create(**owned, class_name="First Year", division="A", semester_ids=[semester.pk])
        course = Course.objects.create(og_code=org, course_name=course_name, course_code=f"C{index}",
                                       department_id=department.pk, course_status="Active")
        CollegeCourses.objects.create(**owned, course_id=course.pk, department_id=department.pk)
        CourseClass.objects.create(**owned, course_id=course.pk, class_id=group.pk, max_enrollment=25)
        staff(f"hod{index}", f"{campus} HOD", 5, college, department_id=department.pk, faculty_sub_role="HOD")
        for offset in range(count):
            number = (index - 1) * 3 + offset + 1
            teacher = staff(f"teacher{number}", f"Demo Teacher {number}", 5, college,
                            department_id=department.pk, faculty_sub_role="TEACHER")
            subject = Subject.objects.create(og_code=org, subject_code=f"{index}{offset + 1}", subject_name=f"{course_name} {offset + 1}")
            CourseSubjects.objects.create(**owned, course_id=course.pk, subject_id=subject.pk,
                                          class_id=group.pk, semester_no=semester.pk)
            FacultyCourseAllocation.objects.create(
                **owned, faculty_id=str(teacher.pk), course_id=course.pk, class_id=group.pk,
                academic_year_id=academic_year.pk, semester_id=semester.pk, subject_id=subject.pk,
            )
        for number in range((index - 1) * 5 + 1, index * 5 + 1):
            student = Candidate.objects.create_user(
                email=f"student{number}@example.test", password=PASSWORD, first_name="Demo", last_name=f"Student {number}",
                **owned, course_id=str(course.pk), class_group_id=str(group.pk), semester_id=str(semester.pk),
                academic_year_id=str(academic_year.pk), department_id=str(department.pk), admission_status="Approved",
                student_status="Active", roll_number=str(number),
            )
            AdmissionApplication.objects.create(
                **owned, candidate_id=str(student.pk), course_id=str(course.pk), class_group_id=str(group.pk),
                academic_year_id=str(academic_year.pk), application_number=f"DEMO-{number:03}",
            )


def verify():
    from rest_framework.test import APIClient

    def login(account, role):
        client = APIClient()
        response = client.post("/api/adminauth/login", {
            "username": f"{account}@example.test", "password": PASSWORD, "role": role,
        }, format="json")
        assert response.data["n"] == 1, (account, response.data.get("msg"))
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['token']}")
        return client

    org = login("org", 1)
    assert len(org.get("/api/adminauth/organization/college-options").data["data"]) == 2
    assert org.get("/api/adminauth/organization/colleges").status_code == 200
    assert org.post("/api/attendance/leave-list", {}, format="json").status_code == 200
    assert len(org.post("/api/candidate/admission-list", {}, format="json").data["data"]) == 10
    from master.models import College
    college_id = str(College.objects.get(college_code="DEMO-1").pk)
    selected = org.post("/api/candidate/admission-list", {}, format="json", HTTP_X_COLLEGE_ID=college_id)
    assert len(selected.data["data"]) == 5
    for number in range(1, 11):
        student = login(f"student{number}", 6)
        assert student.get("/api/feedback/student-feedback").status_code == 200
    for number in range(1, 6):
        login(f"teacher{number}", 5)
    for number in (1, 2):
        login(f"hod{number}", 5)
    college = login("college1", 1)
    assert len(college.post("/api/course/college-course-list", {}, format="json").data["data"]) == 1
    assert college.get("/api/reports/academic/admissions").status_code == 200
    assert college.get("/api/reports/academic/salary").status_code == 403
    assert college.post("/api/candidate/admission-list", {}, format="json").status_code == 403
    student = login("student1", 6)
    feedback_path = "/api/feedback/student-feedback"
    own = student.get(feedback_path).data["teachers"]
    assert len(own) == 3
    assert student.post(feedback_path, {"category": "TEACHER", "rating": 5, "faculty_id": own[0]["id"]}, format="json").status_code == 201
    assert student.post(feedback_path, {"category": "TEACHER", "rating": 6, "faculty_id": own[0]["id"]}, format="json").status_code == 400
    assert college.get(feedback_path).data["count"] == 1
    assert login("college2", 1).get(feedback_path).data["count"] == 0
    assert org.get(feedback_path).data["count"] == 1
    print("Demo logins, college course visibility, reports and feedback isolation passed.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify the demo, then exit")
    args = parser.parse_args()
    os.environ["DJANGO_SETTINGS_MODULE"] = "lms.settings"
    from django.conf import settings
    import django

    with TemporaryDirectory(prefix="lms-college-demo-") as scratch:
        settings.DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": Path(scratch) / "demo.sqlite3"}}
        hasher = "MD5" if args.check else "PBKDF2"
        settings.PASSWORD_HASHERS = [f"django.contrib.auth.hashers.{hasher}PasswordHasher"]
        settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
        settings.MEDIA_ROOT = Path(scratch) / "media"
        settings.ALLOWED_HOSTS = ["127.0.0.1", "localhost", "testserver"]
        settings.CORS_ALLOWED_ORIGINS = ["http://localhost:4200", "http://127.0.0.1:4200"]
        # Prevent the legacy validation module from opening its unused PostgreSQL connection.
        with patch("psycopg2.connect"):
            django.setup()
            from django.apps import apps
            from django.core.management import call_command
            from django.db import connection

            try:
                with connection.schema_editor() as schema:
                    for model in apps.get_models():
                        if model._meta.managed and not model._meta.proxy:
                            schema.create_model(model)
                seed()
                if args.check:
                    verify()
                else:
                    print(f"Demo accounts use @example.test. Password: {PASSWORD}", flush=True)
                    call_command("runserver", "127.0.0.1:8000", use_reloader=False)
            finally:
                connection.close()


if __name__ == "__main__":
    main()
