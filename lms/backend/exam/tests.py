from datetime import timedelta

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from adminauth.models import MenuDetails, Permissions, PortalNotification, UserAdmin, UserAdminToken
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

    def test_author_schedule_attempt_and_mark_sheet(self):
        staff = self.client_for(self.teacher)
        allocation = self.assignment.pk
        def post(action, **kwargs):
            if action == "paper":
                kwargs.update(count=len(kwargs["questions"]), mandatory=1, passing=1,
                              total=len(kwargs["questions"])*2, minutes=10)
            res = staff.post(self.url, dict(action=action, allocation=allocation, **kwargs), format="json")
            self.assertEqual(res.status_code, 201, res.data)
            return res.json()
        items = [dict(text="One", options=["A","B"], marks=2, correct=1),
                 dict(text="Two", options=["A","B"], marks=2, correct=2)]
        self.assertEqual(post("questions", questions=items)["saved"], 2)
        bank = staff.get(self.url, {"allocation":allocation}).json()["data"]
        self.assertEqual(len(bank), 2)
        ids = [post("paper", name=q["text"], questions=[q])["id"] for q in bank]
        self.assertEqual(len(staff.get(self.url, {"allocation":allocation}).json()["sets"]), 2)
        now = timezone.now()
        schedule = dict(name="Midterm", mode="Real", minutes=10, opens=now-timedelta(minutes=1),
                        closes=now+timedelta(minutes=20), sets=ids)
        self.assertEqual(self.client_for(self.admin).post(self.url, dict(schedule, allocation=allocation),
                                                        format="json").status_code, 400)
        large = post("paper", name="Large", questions=bank)["id"]
        self.assertEqual(staff.post(self.url, dict(schedule, sets=[large, ids[0]], allocation=allocation),
                                    format="json").status_code, 400)
        exam = post("publish", **schedule)["id"]
        other = Candidate.objects.create_user(email="other@test.com", username="other", college_id="1",
            og_code="TEST", course_id="1", academic_year_id="2", semester_id="3", class_group_id="4", password="test")
        StudentSubjectAllocation.objects.create(og_code="TEST", college_id="1", course_id=1, academic_year_id=2,
            semester_id=3, class_id=4, subject_id=5, student_id=str(other.pk))
        seen = set()
        for student in (self.student, other):
            client = self.client_for(student)
            start = dict(action="start", id=exam)
            data = client.post(self.url, start).json()
            sheet = {"sheet":data["attempt"]["id"]}
            self.assertEqual(client.get(self.url, sheet).status_code, 404)
            self.assertEqual(data["questions"], client.post(self.url, start).json()["questions"])
            self.assertNotIn("correct", data["questions"][0])
            name = data["questions"][0]["text"]
            seen.add(name)
            answer = 1 if name == "One" else 2
            res = client.post(self.url, dict(action="submit", id=exam, answers={"0":answer}), format="json")
            self.assertEqual(res.json()["attempt"]["score"], 2)
            report = client.get(self.url, sheet).json()
            self.assertTrue(report["passed"])
            self.assertEqual(report["passing"], 1)
            self.assertEqual(report["paper"], name)
            self.assertEqual(report["items"][0]["outcome"], "Correct")
            self.assertEqual(staff.get(self.url, sheet).json(), report)
        self.assertEqual(seen, {"One", "Two"})
        self.assertEqual(self.client_for(self.student).get(self.url, sheet).status_code, 404)

    def test_exam_only_setup_preserves_complaint_permissions(self):
        menu = MenuDetails.objects.get(menu_path="/my-links/complaint-box")
        Permissions.objects.filter(menu_id=menu.pk).update(isActive=False)
        exam = MenuDetails.objects.get(menu_path="/lms/online-exams")
        Permissions.objects.filter(menu_id=exam.pk).update(isActive=False)
        call_command("setup_online_portal", org="TEST", exams_only=True)
        self.assertFalse(Permissions.objects.filter(menu_id=menu.pk, isActive=True).exists())
        for actor in (self.admin, self.teacher, self.student):
            self.assertEqual(self.client_for(actor).get(self.url).status_code, 200)

    def test_notification_scope_and_practice_window(self):
        org = UserAdmin.objects.create_user(email="head@test.com", username="head", role=2, user_type=2,
                                            status=True, og_code="TEST", password="test")
        Candidate.objects.create_user(email="outside@test.com", username="outside", college_id="1",
            og_code="TEST", course_id="1", academic_year_id="2", semester_id="3", class_group_id="4", password="test")
        now = timezone.now()
        body = dict(allocation=self.assignment.pk, name="Anytime", mode="Practice", minutes=15,
            opens=now+timedelta(hours=1), closes=now+timedelta(hours=2),
            questions=[dict(text="Pick", options=["1","2"], correct=1, marks=2)])
        response = self.client_for(self.admin).post(self.url, body, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        notices = PortalNotification.objects.filter(destination="exams", college_id="1")
        self.assertEqual(set(notices.values_list("recipient_id", flat=True)), {self.teacher.pk, org.pk, self.student.pk})
        self.assertEqual(notices.count(), 3)
        teacher = self.client_for(self.teacher).get(self.url).json()["data"][0]
        self.assertFalse(teacher["can_review"])
        client = self.client_for(self.student)
        self.assertTrue(client.get(self.url).json()["identity"]["student_id"])
        start = client.post(self.url, dict(action="start", id=response.data["id"]))
        self.assertEqual(start.status_code, 200)
        attempt = OnlineAttempt.objects.get()
        self.assertEqual(attempt.deadline - attempt.started, timedelta(minutes=15))

    def test_paper_limits_and_mandatory_timeout(self):
        staff = self.client_for(self.teacher)
        items = [dict(text=t, options=["A","B"], marks=2, correct=1, time_to_solve=3) for t in ("One","Two")]
        body = dict(action="paper", allocation=self.assignment.pk, name="Maths A", minutes=6, count=2,
                    total=4, passing=2, mandatory=2, questions=items)
        for change in [dict(minutes=5),dict(count=1),dict(total=3),dict(passing=5),dict(mandatory=3)]:
            self.assertEqual(staff.post(self.url, {**body, **change}, format="json").status_code, 400)
        paper_id = staff.post(self.url, body, format="json").data["id"]
        exam = dict(allocation=self.assignment.pk, name="Maths", mode="Practice", minutes=6,
                    closes=timezone.now()+timedelta(hours=1), sets=[paper_id])
        self.assertEqual(staff.post(self.url, dict(exam,minutes=7),format="json").status_code,400)
        pk = staff.post(self.url,exam,format="json").data["id"]
        client = self.client_for(self.student)
        client.post(self.url,dict(action="start",id=pk))
        submit = dict(id=pk,action="submit",answers={"0":1})
        self.assertEqual(client.post(self.url,submit,format="json").status_code,400)
        client.post(self.url,dict(submit,action="save"),format="json")
        OnlineAttempt.objects.update(deadline=timezone.now()-timedelta(seconds=1))
        sheet = client.get(self.url,{"sheet":OnlineAttempt.objects.get().pk}).json()
        self.assertEqual(sheet["score"],2)
        self.assertFalse(sheet["passed"])
