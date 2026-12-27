from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from adminauth.models import UserAdmin
from candidate.models import Candidate
from usermanagement.models import Designation


class ComplaintTests(TestCase):
    url = "/api/ticket/complaints"

    def test_private_thread_and_admin_status(self):
        for code in ("ADMIN_PORTAL", "STUDENT_PORTAL"):
            Designation.objects.create(role_code=code, role_name=code, og_code="TEST")
        call_command("setup_online_portal", org="TEST")
        def client(name, role=6, college="1"):
            model = Candidate if role == 6 else UserAdmin
            attrs = {} if role == 6 else dict(role=role, user_type=role, status=True)
            user = model.objects.create_user(username=name, email=name+"@test.com", first_name=name,
                password="test", college_id=college, og_code="TEST", **attrs)
            api = APIClient()
            api.force_authenticate(user=user)
            return api
        author, other = client("Anita"), client("Sam")
        admin, outside = client("Dean", 3), client("Other", 3, "2")
        submission = dict(category="Fees", subject="Receipt", description="Missing receipt")
        pk = author.post(self.url, submission).data["id"]
        self.assertEqual(admin.post(self.url, submission).status_code, 403)
        self.assertEqual(client("Org", 2).get(self.url).status_code, 403)
        self.assertEqual(admin.get(self.url).data["data"][0]["author_name"], "Anita")
        reply = dict(id=pk, status="In progress", message="Checking")
        for outsider in (other, outside):
            self.assertEqual(outsider.get(self.url).data["data"], [])
            self.assertEqual(outsider.post(self.url, reply).status_code, 404)
        self.assertEqual(author.post(self.url, reply).status_code, 403)
        self.assertEqual(admin.post(self.url, reply).status_code, 200)
        self.assertEqual(author.post(self.url, dict(id=pk, message="Thank you")).status_code, 200)
        admin.post(self.url, dict(id=pk, message="Sent", status="Resolved"))
        row = author.get(self.url).data["data"][0]
        self.assertEqual(row["status"], "Resolved")
        self.assertEqual(len(row["history"]), 3)
        self.assertEqual(author.post(self.url, dict(id=pk, message="Again")).status_code, 403)
