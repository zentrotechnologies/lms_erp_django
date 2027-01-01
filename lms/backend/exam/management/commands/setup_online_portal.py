from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from adminauth.models import MenuDetails, Permissions, UserAdmin
from adminauth.portal import is_teaching_staff
from exam.models import ExamSet, OnlineExam, OnlineAttempt, SavedPaper
from questionbank.models import Question, QuestionOption
from ticket.models import Complaint
from usermanagement.models import Designation


class Command(BaseCommand):
    help = "Create missing online exam and complaint tables and grant portal menus for one organization."

    def add_arguments(self, parser):
        parser.add_argument("--org", required=True)

        parser.add_argument("--exams-only", action="store_true",
                            help="Set up exam access without changing complaint permissions.")
        parser.add_argument("--manual-schema", action="store_true",
                            help="For installations managed by SQL scripts instead of Django migrations.")

    def handle(self, org, manual_schema=False, exams_only=False, **options):
        groups = list(Designation.objects.filter(og_code=org, isActive=True, is_active=True))
        if not groups:
            raise CommandError("No active portal designations for this organization.")
        tables = set(connection.introspection.table_names())
        models = [ExamSet, Question, QuestionOption, OnlineExam, OnlineAttempt, SavedPaper]
        if not exams_only:
            models.append(Complaint)
        missing = [model for model in models if model._meta.db_table not in tables]
        if not manual_schema and any(model not in (Question, QuestionOption) for model in missing):
            raise CommandError("Run the exam and ticket migrations before setting up the menus.")
        additions = []
        # Manual installations can already have the original exam tables.
        if manual_schema:
            with connection.cursor() as cursor:
                for model, names in ((OnlineExam, ("mandatory",)), (SavedPaper, ("minutes", "mandatory", "passing"))):
                    if model in missing:
                        continue
                    columns = {c.name for c in connection.introspection.get_table_description(cursor, model._meta.db_table)}
                    additions.extend((model, model._meta.get_field(name)) for name in names if name not in columns)
        if missing or additions:
            with connection.schema_editor() as editor:
                for model in missing:
                    editor.create_model(model)
                for model, field in additions:
                    editor.add_field(model, field)
        admins = {"STUDENT_PORTAL", "COLLEGE_ADMIN_PORTAL", "ADMIN_PORTAL"}
        exams = admins | {"ORG_ADMIN_PORTAL", "FACULTY_PORTAL", "HOD_PORTAL"}
        exam_ids = {g.pk for g in groups if g.role_code.upper() in exams}
        box_ids = {g.pk for g in groups if g.role_code.upper() in admins}
        allowed = {g.pk for g in groups}
        for user in UserAdmin.objects.filter(og_code=org, role__in=[2, 3, 5]):
            if user.designation in allowed:
                if user.role in (2, 3) or is_teaching_staff(user):
                    exam_ids.add(user.designation)
                if user.role == 3:
                    box_ids.add(user.designation)
        with transaction.atomic():
            self.grant("/lms/online-exams", "Online MCQ exams", "bi-ui-checks", 81, exam_ids)
            if not exams_only:
                self.grant("/my-links/complaint-box", "Complaint box", "bi-chat-left-text", 82, box_ids)

    def grant(self, path, name, icon, order, roles):
        menu, _ = MenuDetails.objects.update_or_create(menu_path=path, defaults={
            "menu_name": name, "menu_icon": icon, "parent_id": 0, "sort_order": order,
            "user_type": "1", "isActive": True,
        })
        for role in roles:
            grant = Permissions.objects.filter(role_id=role, menu_id=menu.pk)
            if not grant.update(isActive=True):
                Permissions.objects.create(role_id=role, menu_id=menu.pk)
        self.stdout.write(f"{name} granted to {len(roles)} designations")
