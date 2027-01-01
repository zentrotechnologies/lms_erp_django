from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Q, Exists, OuterRef
from adminauth.models import PortalNotification, UserAdmin
from django.utils import timezone
from rest_framework import serializers as s
from rest_framework.exceptions import PermissionDenied, NotFound, ValidationError
from rest_framework.response import Response

from adminauth.navigation import has_portal_menu
from adminauth.portal import PortalView, is_portal_admin, is_teaching_staff, person_name
from candidate.models import Candidate
from course.models import Course, FacultyCourseAllocation, StudentSubjectAllocation, Subject
from helpers.college_scope import current_scope, current_college
from master.models import AcademicYear, ClassGroup, Semester, College
from questionbank.models import Question, QuestionOption
from .models import ExamSet, OnlineExam, OnlineAttempt, SavedPaper


class Item(s.Serializer):
    time_to_solve = s.IntegerField(min_value=1, max_value=1440, default=1)
    text = s.CharField(max_length=3000)
    options = s.ListField(child=s.CharField(max_length=800), min_length=2, max_length=6)
    correct = s.IntegerField(min_value=1, max_value=6)
    marks = s.DecimalField(max_digits=6, decimal_places=2, min_value=Decimal("0.01"))

    def validate(self, data):
        if len(set(o.casefold() for o in data["options"])) != len(data["options"]):
            raise ValidationError("Each option must be different.")
        if data["correct"] > len(data["options"]):
            raise ValidationError("Select a valid correct option.")
        data["marks"] = str(data["marks"])
        return data


class Author(s.Serializer):
    allocation = s.IntegerField(min_value=1, max_value=2**63-1)
    questions = Item(many=True, min_length=1, max_length=200)


class Paper(Author):
    name = s.CharField(max_length=255)
    minutes = s.IntegerField(min_value=1, max_value=1440)
    count = s.IntegerField(min_value=1, max_value=200)
    mandatory = s.IntegerField(min_value=0, max_value=200)
    passing = s.DecimalField(max_digits=8, decimal_places=2, min_value=Decimal("0.01"))
    total = s.DecimalField(max_digits=8, decimal_places=2, min_value=Decimal("0.01"))

    def validate(self, data):
        items = data["questions"]
        if len(items) != data["count"] or data["mandatory"] > len(items):
            raise ValidationError({"msg": "Check the question count and minimum answers."})
        if total(items) != data["total"] or data["passing"] > data["total"]:
            raise ValidationError({"msg": "Check total marks and passing marks."})
        if sum(q["time_to_solve"] for q in items) > data["minutes"]:
            raise ValidationError({"msg": "Selected questions exceed the time limit."})
        if len({q["text"].casefold() for q in items}) != len(items):
            raise ValidationError({"msg": "Select distinct questions."})
        return data


class Publish(s.Serializer):
    allocation = s.IntegerField(min_value=1, max_value=2**63-1)
    name = s.CharField(max_length=255)
    mode = s.ChoiceField(choices=["Practice", "Real"])
    minutes = s.IntegerField(min_value=1, max_value=1440)
    opens = s.DateTimeField(required=False)
    closes = s.DateTimeField()
    questions = Item(many=True, min_length=1, max_length=200, required=False)
    sets = s.ListField(child=s.IntegerField(min_value=1, max_value=2**63-1), min_length=1,
                       max_length=20, required=False)

    def validate(self, data):
        if data["mode"] == "Practice":
            data["opens"] = timezone.now()
        elif "opens" not in data:
            raise ValidationError({"msg": "Enter an opening time for a real exam."})
        if data["closes"] <= max(timezone.now(), data["opens"]):
            raise ValidationError("The closing time must be in the future and after opening.")
        if bool(data.get("sets")) == bool(data.get("questions")):
            raise ValidationError("Select paper sets or enter questions.")
        return data


def allocation_rows(user):
    rows = FacultyCourseAllocation.objects.filter(og_code=user.og_code, isActive=True,
        class_id__isnull=False, semester_id__isnull=False)
    if not is_portal_admin(user):
        rows = rows.filter(faculty_id=str(user.pk))
    if current_scope() and not current_college():
        return rows.none()
    if not current_scope() and user.role != 2 and user.college_id:
        rows = rows.filter(college_id=user.college_id)
    return rows.order_by("id")


def class_labels(org, keys):
    if not keys:
        return {}
    years, courses, groups, semesters, subjects = zip(*keys)
    def names(model, ids, field, **filters):
        return dict(model.objects.filter(pk__in=set(ids), **filters).values_list("pk", field))
    columns = [
        names(AcademicYear, years, "academic_year_name", og_code=org),
        names(Course, courses, "course_name", og_code=org),
        {pk: " ".join(filter(None, [name, division, batch])) for pk, name, division, batch in
         ClassGroup.objects.filter(og_code=org, pk__in=set(groups)).values_list("pk", "class_name", "division", "batch_name")},
        names(Semester, semesters, "semester_name"),
        names(Subject, subjects, "subject_name", og_code=org),
    ]
    return {key: " · ".join(column.get(pk) or str(pk) for column, pk in zip(columns, key)) for key in keys}


def allocations(user):
    result = {}
    for row in allocation_rows(user):
        key = (row.academic_year_id, row.course_id, row.class_id, row.semester_id, row.subject_id)
        result.setdefault(key, row.pk)
    labels = class_labels(user.og_code, result)
    return [{"id": pk, "label": labels[key]} for key, pk in result.items()]


def bank(user, assignment):
    # Older bank entries store one or more IDs in JSON and have no organization column value.
    def matches(direct, legacy, expected):
        if direct is not None:
            return direct == expected
        values = legacy if isinstance(legacy, list) else [legacy]
        return any(str(value) == str(expected) for value in values)

    owned = Q(og_code=user.og_code) | Q(og_code__isnull=True) | Q(og_code="")
    rows = Question.objects.filter(owned, isActive=True, is_archive=False, createdBy=str(user.pk)).filter(
        Q(course_id=assignment.course_id) | Q(course_id__isnull=True),
        Q(subject_id=assignment.subject_id) | Q(subject_id__isnull=True))
    questions = []
    for q in rows.order_by("-id").iterator(chunk_size=200):
        if matches(q.course_id, q.course, assignment.course_id) and matches(q.subject_id, q.subject, assignment.subject_id):
            questions.append(q)
            if len(questions) == 200:
                break
    choices = {}
    for pk, number, answer in QuestionOption.objects.filter(owned, question_id__in=[q.pk for q in questions],
            isActive=True).order_by("option").values_list("question_id", "option", "option_answer"):
        choices.setdefault(pk, []).append((number, answer))
    result = []
    for q in questions:
        options = choices.get(q.pk, [])
        data = Item(data=dict(text=q.question_text, options=[v for _, v in options],
                              correct=q.correct_option, marks=q.marks, time_to_solve=q.time_to_solve or 1))
        if [k for k, _ in options] == list(range(1, len(options)+1)) and data.is_valid():
            result.append(data.validated_data)
    return result


def saved_papers(user, row):
    return SavedPaper.objects.filter(owner_id=user.pk, og_code=user.og_code,
        college_id=row.college_id, course_id=row.course_id, subject_id=row.subject_id)


def total(items):
    marks = sum(Decimal(item["marks"]) for item in items)
    if marks > Decimal("999999.99"):
        raise ValidationError({"msg": "Total marks exceed the exam limit."})
    return marks


def save_questions(user, row, items):
    for item in items:
        q = Question.objects.create(og_code=user.og_code, createdBy=str(user.pk),
            course_id=row.course_id, subject_id=row.subject_id, course=[str(row.course_id)],
            subject=[str(row.subject_id)], tc_id=row.college_id, type_of_question="MCQ",
            question_text=item["text"], time_to_solve=item["time_to_solve"], marks=item["marks"], correct_option=item["correct"])
        QuestionOption.objects.bulk_create([
            QuestionOption(og_code=user.og_code, createdBy=str(user.pk), question_id=q.pk,
                           option=index, option_answer=text)
            for index, text in enumerate(item["options"], 1)])


def assigned(attempt):
    snapshot = attempt.exam.questions
    if isinstance(snapshot, list):  # original single-paper exams
        return {"name": "Original paper", "questions": snapshot}
    sets = snapshot["sets"]
    return sets[(attempt.pk - 1) % len(sets)]


def breakdown(attempt):
    for i, item in enumerate(assigned(attempt)["questions"]):
        answer = attempt.answers.get(str(i))
        correct = answer == item["correct"]
        yield {"number": i+1, "maximum": item["marks"], "earned": item["marks"] if correct else "0",
               "outcome": "Correct" if correct else "Incorrect" if answer else "Unanswered"}


def student_details(student):
    if not student:
        return {}
    return dict(student=person_name(student), roll=student.roll_number,
                student_id=student.university_prn or student.admission_number or str(student.pk))


def notify_schedule(exam, row):
    paper = exam.paper
    scope = dict(og_code=row.og_code, college_id=row.college_id, isActive=True, course_id=row.course_id,
                 class_id=row.class_id, semester_id=row.semester_id, academic_year_id=row.academic_year_id,
                 subject_id=row.subject_id)
    enrolled = set(StudentSubjectAllocation.objects.filter(**scope).values_list("student_id", flat=True))
    faculty = set(FacultyCourseAllocation.objects.filter(**scope).values_list("faculty_id", flat=True))
    students = Candidate.objects.filter(og_code=row.og_code, college_id=row.college_id, isActive=True,
        academic_year_id=str(row.academic_year_id), course_id=str(row.course_id),
        class_group_id=str(row.class_id), semester_id=str(row.semester_id))
    # Organization admins have no campus, so query them separately from campus-scoped staff.
    admins = UserAdmin._base_manager.filter(og_code=row.og_code, role=2, isActive=True, status=True, deactivate=False)
    teachers = UserAdmin.objects.filter(og_code=row.og_code, college_id=row.college_id,
                                       role=5, isActive=True, status=True, deactivate=False)
    recipients = {("staff", pk) for pk in admins.values_list("pk", flat=True)}
    recipients.update(("staff", p.pk) for p in teachers if str(p.pk) in faculty and is_teaching_staff(p))
    recipients.update(("student", pk) for pk in students.values_list("pk", flat=True) if str(pk) in enrolled)
    message = f"{paper.name} · {paper.time_to_solve} min. Open Online MCQ exams for the schedule."
    PortalNotification.objects.bulk_create([
        PortalNotification(og_code=row.og_code, college_id=row.college_id, destination="exams",
            recipient_kind=kind, recipient_id=pk, title=f"{paper.question_type} exam scheduled", message=message[:300])
        for kind, pk in recipients], batch_size=500)


def available(user, include_assigned=False):
    rows = OnlineExam.objects.select_related("paper").filter(
        paper__og_code=user.og_code, paper__isActive=True, paper__exam_type="ONLINE_MCQ")
    college = current_college() or (user.college_id if getattr(user, "role", None) != 2 else None)
    if college:
        rows = rows.filter(paper__college=college)
    if isinstance(user, Candidate):
        placement = [user.academic_year_id, user.course_id, user.class_group_id, user.semester_id]
        if not all(str(value).isdigit() for value in placement):
            return rows.none()
        year, course, group, semester = map(int, placement)
        subjects = StudentSubjectAllocation.objects.filter(og_code=user.og_code, student_id=str(user.pk),
            academic_year_id=year, course_id=course, class_id=group, semester_id=semester, isActive=True)
        rows = rows.filter(paper__academic_year_id=year, paper__course_id=course, paper__class_group_id=group,
                           paper__semester_id=semester, subject_id__in=subjects.values("subject_id"))
    elif not is_portal_admin(user):
        access = Q(paper__createdBy=str(user.pk))
        if include_assigned:
            matches = allocation_rows(user).filter(academic_year_id=OuterRef("paper__academic_year_id"),
                course_id=OuterRef("paper__course_id"), class_id=OuterRef("paper__class_group_id"),
                semester_id=OuterRef("paper__semester_id"), subject_id=OuterRef("subject_id"))
            access |= Q(Exists(matches))
        rows = rows.filter(access)
    return rows.order_by("-opens", "-pk")


def finish(attempt, now):
    if attempt.submitted:
        return
    attempt.score = sum(Decimal(row["earned"]) for row in breakdown(attempt))
    attempt.submitted = min(now, attempt.deadline)
    attempt.save(update_fields=["answers", "score", "submitted"])


def result(attempt):
    return {"id": attempt.pk, "score": attempt.score, "submitted": attempt.submitted, "deadline": attempt.deadline,
            "answered": len(attempt.answers)}


def expire(rows, now):
    with transaction.atomic():
        for attempt in rows.filter(submitted=None, deadline__lte=now).select_related("exam").select_for_update():
            finish(attempt, now)


class OnlineExams(PortalView):
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        user = request.user
        self.student = isinstance(user, Candidate)
        if not (self.student or is_portal_admin(user) or is_teaching_staff(user)):
            raise PermissionDenied()
        if not has_portal_menu(user, "/lms/online-exams"):
            raise PermissionDenied()

    def get(self, request):
        user = request.user
        exams = available(user)
        now = timezone.now()
        if not self.student and request.query_params.get("allocation"):
            pk = s.IntegerField(min_value=1, max_value=2**63-1).run_validation(request.query_params["allocation"])
            assignment = allocation_rows(user).filter(pk=pk).first()
            if not assignment:
                raise NotFound()
            return Response({"data": bank(user, assignment), "sets": [
                dict(id=row.pk, name=row.name, count=len(row.questions), total=total(row.questions),
                     minutes=row.minutes, mandatory=row.mandatory, passing=row.passing)
                for row in saved_papers(user, assignment).order_by("-pk")]})
        if "sheet" in request.query_params:
            pk = s.IntegerField(min_value=1, max_value=2**63-1).run_validation(request.query_params["sheet"])
            rows = OnlineAttempt.objects.filter(pk=pk, exam__in=exams)
            if self.student:
                rows = rows.filter(student_id=user.pk)
            expire(rows, now)
            attempt = rows.select_related("exam").filter(submitted__isnull=False).first()
            if not attempt:
                raise NotFound()
            student = Candidate.objects.filter(og_code=user.og_code, pk=attempt.student_id).first()
            paper = attempt.exam.paper
            college = College.objects.filter(og_code=user.og_code, pk=paper.college).first()
            subject = Subject.objects.filter(og_code=user.og_code, pk=attempt.exam.subject_id).first()
            passed = None if not paper.passing_marks else (
                attempt.score >= paper.passing_marks and len(attempt.answers) >= attempt.exam.mandatory)
            return Response(dict(result(attempt), **student_details(student),
                university=college.university_name if college else None,
                subject=subject.subject_name if subject else None, code=subject.subject_code if subject else None,
                passing=paper.passing_marks, passed=passed, mandatory=attempt.exam.mandatory,
                exam=attempt.exam_id, started=attempt.started,
                paper=assigned(attempt)["name"], items=list(breakdown(attempt))))
        if not self.student and request.query_params.get("results"):
            pk = s.IntegerField(min_value=1, max_value=2**63-1).run_validation(request.query_params["results"])
            exam = exams.filter(pk=pk).first()
            if not exam:
                raise NotFound()
            expire(exam.attempts, now)
            attempts = list(exam.attempts.order_by("started"))
            names = {p.pk: person_name(p) or p.email for p in Candidate.objects.filter(
                og_code=user.og_code, pk__in=[r.student_id for r in attempts])}
            return Response({"data": [dict(result(r), student=names.get(r.student_id, "Former student"))
                                      for r in attempts]})
        mine = {}
        if self.student:
            attempts = OnlineAttempt.objects.filter(student_id=user.pk, exam__in=exams)
            expire(attempts, now)
            mine = {r.exam_id: result(r) for r in attempts}
        colleges = {str(pk): name for pk, name in College.objects.filter(og_code=user.og_code).values_list("id", "college_name")}
        data = []
        papers = list(available(user, include_assigned=True).defer("questions"))
        keys = [(r.paper.academic_year_id, r.paper.course_id, r.paper.class_group_id,
                 r.paper.semester_id, r.subject_id) for r in papers]
        labels = class_labels(user.og_code, keys)
        for exam, key in zip(papers, keys):
            paper = exam.paper
            data.append(dict(id=exam.id, name=paper.name, mode=paper.question_type,
                label=labels[key],
                college=colleges.get(paper.college), minutes=paper.time_to_solve, total=paper.total_marks,
                can_review=is_portal_admin(user) or paper.createdBy == str(user.pk),
                mandatory=exam.mandatory, passing=paper.passing_marks, sets=paper.no_of_sets, count=paper.no_of_questions, opens=exam.opens, closes=exam.closes, attempt=mine.get(exam.pk)))
        return Response({"data": data, "now": now, "student": self.student,
            "identity": student_details(user) if self.student else None,
            "needs_college": bool(current_scope() and not current_college()),
            "allocations": [] if self.student else allocations(user)})

    @transaction.atomic
    def post(self, request):
        user = request.user
        if not self.student:
            action = request.data.get("action", "publish")
            serializer = {"questions": Author, "paper": Paper, "publish": Publish}.get(str(action))
            if not serializer:
                raise ValidationError({"msg": "Unknown exam action."})
            fields = serializer(data=request.data)
            fields.is_valid(raise_exception=True)
            values = fields.validated_data
            row = allocation_rows(user).filter(pk=values["allocation"]).first()
            if not row:
                raise PermissionDenied("Choose a teaching assignment in the selected college.")
            if action == "questions":
                save_questions(user, row, values["questions"])
                return Response({"saved": len(values["questions"])}, status=201)
            if action == "paper":
                total(values["questions"])
                if saved_papers(user, row).filter(name__iexact=values["name"]).exists():
                    raise ValidationError({"msg": "Use a different set name for this subject."})
                saved = SavedPaper.objects.create(owner_id=user.pk, og_code=user.og_code,
                    college_id=row.college_id, course_id=row.course_id, subject_id=row.subject_id,
                    name=values["name"], questions=values["questions"], minutes=values["minutes"],
                    passing=values["passing"], mandatory=values["mandatory"])
                return Response({"id": saved.pk}, status=201)
            ids = values.get("sets")
            if ids:
                selected = saved_papers(user, row).in_bulk(ids)
                if len(selected) != len(ids):
                    raise ValidationError({"msg": "Select distinct paper sets for this subject."})
                sets = [{"name": selected[i].name, "questions": selected[i].questions} for i in ids]
                if len({(len(item["questions"]), total(item["questions"])) for item in sets}) != 1:
                    raise ValidationError({"msg": "All sets must have the same question count and total marks."})
                first = selected[ids[0]]
                if len({(p.minutes, p.passing, p.mandatory) for p in selected.values()}) != 1:
                    raise ValidationError({"msg": "Selected sets must have matching duration, pass mark and minimum answers."})
                if first.minutes and first.minutes != values["minutes"]:
                    raise ValidationError({"msg": "Duration must match the selected paper."})
                questions = sets[0]["questions"]
            else:
                questions = values["questions"]
            paper = ExamSet.all_sets.create(og_code=user.og_code, createdBy=str(user.pk), college=row.college_id,
                academic_year_id=row.academic_year_id, course_id=row.course_id, course=row.course_id,
                class_group_id=row.class_id, semester_id=row.semester_id, name=values["name"],
                question_type=values["mode"], exam_type="ONLINE_MCQ", status="PUBLISHED",
                time_to_solve=values["minutes"], no_of_questions=len(questions), no_of_sets=len(ids) if ids else 1,
                passing_marks=first.passing if ids else 0, total_marks=total(questions))
            exam = OnlineExam.objects.create(paper=paper, subject_id=row.subject_id,
                                             mandatory=first.mandatory if ids else 0, questions={"sets": sets} if ids else questions,
                                             opens=values["opens"], closes=values["closes"])
            notify_schedule(exam, row)
            return Response({"id": exam.pk}, status=201)

        pk = s.IntegerField(min_value=1, max_value=2**63-1).run_validation(request.data.get("id"))
        action = s.ChoiceField(choices=["start", "save", "submit"]).run_validation(request.data.get("action"))
        exam = available(user).filter(pk=pk).first()
        if not exam:
            raise NotFound()
        Candidate.objects.select_for_update().get(pk=user.pk)
        attempt = exam.attempts.select_for_update().filter(student_id=user.pk).first()
        now = timezone.now()
        if not attempt:
            if action != "start" or not exam.opens <= now < exam.closes:
                raise ValidationError({"msg": "This exam is not open."})
            attempt = OnlineAttempt.objects.create(exam=exam, student_id=user.pk, started=now,
                deadline=min(exam.closes, now + timedelta(minutes=exam.paper.time_to_solve)))
        if now >= attempt.deadline:
            finish(attempt, now)
        if attempt.submitted:
            return Response({"attempt": result(attempt), "now": now})
        questions = assigned(attempt)["questions"]
        if action in ("save", "submit"):
            answers = s.DictField(child=s.IntegerField(min_value=1, max_value=6)).run_validation(request.data.get("answers"))
            for index, answer in answers.items():
                if (not index.isdecimal() or len(index) > 3 or str(int(index)) != index
                        or int(index) >= len(questions) or answer > len(questions[int(index)]["options"])):
                    raise ValidationError({"msg": "Invalid answer."})
            attempt.answers = answers
            if action == "submit":
                if len(answers) < exam.mandatory:
                    raise ValidationError({"msg": f"Answer at least {exam.mandatory} questions before submitting."})
                finish(attempt, now)
            else:
                attempt.save(update_fields=["answers"])
        data = {"attempt": result(attempt), "now": now}
        if action == "start":
            data.update(answers=attempt.answers, questions=[{k: q[k] for k in ("text", "options", "marks")}
                                                         for q in questions])
        return Response(data)
