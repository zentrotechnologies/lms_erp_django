from datetime import timedelta

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from adminauth.models import UserAdmin, UserAdminToken
from master.models import College, OrganizationCollegeSettings
from candidate.models import Candidate
from course.models import FacultyCourseAllocation, StudentSubjectAllocation
from usermanagement.models import Designation
from questionbank.models import Question, QuestionOption
from .models import ExamSet, OnlineAttempt


class ExamTests(TestCase):
    url = "/api/exam/online"

    @classmethod
    def setUpTestData(cls):
        def group(code):
            return Designation.objects.create(role_name=code, role_code=code, og_code="TEST")
        group("STUDENT_PORTAL")
        group("ADMIN_PORTAL")
        cls.admin = UserAdmin.objects.create_user(email="admin@test.com", username="admin", role=3,
            user_type=3, status=True, college_id="1", og_code="TEST", password="test")
        cls.teacher = UserAdmin.objects.create_user(email="teacher@test.com", username="teacher", role=5,
            user_type=5, faculty_sub_role="TEACHER", designation=group("TEACHER").pk,
            status=True, college_id="1", og_code="TEST", password="test")
        cls.student = Candidate.objects.create_user(email="s@test.com", username="student", college_id="1",
            og_code="TEST", course_id="1", academic_year_id="2", semester_id="3", class_group_id="4", password="test")
        scope = dict(og_code="TEST", college_id="1", course_id=1, academic_year_id=2,
                     semester_id=3, class_id=4, subject_id=5)
        cls.assignment = FacultyCourseAllocation.objects.create(faculty_id=str(cls.teacher.pk), **scope)
        StudentSubjectAllocation.objects.create(student_id=str(cls.student.pk), **scope)
        call_command("setup_online_portal", org="TEST")

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def publish(self, user, mode):
        now = timezone.now()
        response = self.client_for(user).post(self.url, dict(allocation=self.assignment.pk, name="Quiz",
            mode=mode, minutes=15, opens=now-timedelta(minutes=1), closes=now+timedelta(minutes=4),
            questions=[dict(text="2+2", options=["3", "4"], correct=2, marks=2.5)]), format="json")
        self.assertEqual(response.status_code, 201, response.data)
        return response.data["id"]

    def test_resume_submit_score_and_no_retake(self):
        pk = self.publish(self.teacher, "Practice")
        self.assertFalse(ExamSet.objects.exists())
        client = self.client_for(self.student)
        self.assertEqual(client.get(self.url).data["data"][0]["id"], pk)
        def send(action, **extra):
            return client.post(self.url, dict(id=pk, action=action, **extra), format="json").json()
        start = send("start")
        self.assertNotIn("correct", start["questions"][0])
        send("save", answers={"0": 2})
        retry = send("start")
        self.assertEqual(retry["answers"], {"0": 2})
        self.assertEqual(retry["attempt"]["deadline"], start["attempt"]["deadline"])
        self.assertEqual(send("submit", answers={"0": 2})["attempt"]["score"], 2.5)
        self.assertNotIn("questions", send("start"))
        self.assertEqual(send("submit", answers={"0": 1})["attempt"]["score"], 2.5)
        self.assertEqual(OnlineAttempt.objects.count(), 1)
        self.assertEqual(self.client_for(self.teacher).get(self.url, {"results": pk}).json()["data"][0]["score"], 2.5)

    def test_expiry_ignores_late_changes(self):
        pk = self.publish(self.admin, "Real")
        client = self.client_for(self.student)
        client.post(self.url, {"action":"start", "id":pk}, format="json")
        attempt = OnlineAttempt.objects.get()
        self.assertEqual(attempt.exam.closes, attempt.deadline)
        client.post(self.url, {"action":"save", "id":pk, "answers":{"0":1}}, format="json")
        OnlineAttempt.objects.update(deadline=timezone.now()-timedelta(seconds=1))
        response = client.post(self.url, {"action":"submit", "id":pk, "answers":{"0":2}}, format="json")
        self.assertEqual(response.json()["attempt"]["score"], 0)
        self.assertTrue(response.json()["attempt"]["submitted"])

    def test_subject_and_creator_boundaries(self):
        pk = self.publish(self.admin, "Real")
        StudentSubjectAllocation.objects.update(subject_id=6)
        client = self.client_for(self.student)
        self.assertEqual(client.get(self.url).data["data"], [])
        self.assertEqual(client.post(self.url, {"id":pk, "action":"start"}).status_code, 404)
        self.assertEqual(self.client_for(self.teacher).get(self.url, {"results":pk}).status_code, 404)

    def test_bank_respects_ownership_subject_and_legacy_json(self):
        for user, subject in ((self.teacher, "5"), (self.admin, "5"), (self.teacher, "7")):
            q = Question.objects.create(createdBy=str(user.pk), course=["1"], subject=subject,
                question_text="Choose", correct_option=1, marks=1)
            for number in (1, 2):
                QuestionOption.objects.create(question_id=q.pk, option=number, option_answer=str(number))
        client = self.client_for(self.teacher)
        self.assertEqual(len(client.get(self.url, {"allocation":self.assignment.pk}).json()["data"]), 1)
        self.assertEqual(len(client.get(self.url).json()["allocations"]), 1)

    def test_closed_browser_is_graded_by_command(self):
        pk = self.publish(self.teacher, "Real")
        client = self.client_for(self.student)
        client.post(self.url, {"action":"start", "id":pk})
        client.post(self.url, {"action":"save", "id":pk, "answers":{"0":2}}, format="json")
        OnlineAttempt.objects.update(deadline=timezone.now()-timedelta(seconds=1))
        call_command("finish_online_exams")
        attempt = OnlineAttempt.objects.get()
        self.assertEqual(attempt.score, 2.5)
        self.assertEqual(attempt.submitted, attempt.deadline)

    def test_org_admin_uses_selected_college(self):
        OrganizationCollegeSettings.objects.create(og_code="TEST", enabled=True)
        College.objects.create(id=1, college_name="Home", college_code="HOME", og_code="TEST")
        College.objects.create(id=2, college_name="Other", college_code="OTHER", og_code="TEST")
        Designation.objects.create(og_code="TEST", role_name="Org", role_code="ORG_ADMIN_PORTAL")
        org = UserAdmin.objects.create_user(email="org@test.com", username="org", role=2,
            user_type=2, status=True, og_code="TEST", password="test")
        call_command("setup_online_portal", org="TEST")
        token = org.token
        UserAdminToken.objects.create(user_id=str(org.pk), authToken=token)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Bearer "+token)
        listing = client.get(self.url)
        self.assertEqual(listing.status_code, 200, listing.data)
        self.assertTrue(listing.data["needs_college"])
        self.assertEqual(listing.data["allocations"], [])
        self.assertEqual(len(client.get(self.url, HTTP_X_COLLEGE_ID="1").data["allocations"]), 1)
        self.assertEqual(client.get(self.url, HTTP_X_COLLEGE_ID="2").data["allocations"], [])
