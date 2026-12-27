from datetime import timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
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
from .models import ExamSet, OnlineExam, OnlineAttempt


class Item(s.Serializer):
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


class Publish(s.Serializer):
    allocation = s.IntegerField(min_value=1, max_value=2**63-1)
    name = s.CharField(max_length=255)
    mode = s.ChoiceField(choices=["Practice", "Real"])
    minutes = s.IntegerField(min_value=1, max_value=1440)
    opens = s.DateTimeField()
    closes = s.DateTimeField()
    questions = Item(many=True, min_length=1, max_length=200)

    def validate(self, data):
        if data["closes"] <= max(timezone.now(), data["opens"]):
            raise ValidationError("The closing time must be in the future and after opening.")
        if sum(Decimal(q["marks"]) for q in data["questions"]) > Decimal("999999.99"):
            raise ValidationError("Total marks exceed the exam limit.")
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
                              correct=q.correct_option, marks=q.marks))
        if [k for k, _ in options] == list(range(1, len(options)+1)) and data.is_valid():
            result.append(data.validated_data)
    return result


def available(user):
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
        rows = rows.filter(paper__createdBy=str(user.pk))
    return rows.order_by("-opens", "-pk")


def finish(attempt, now):
    if attempt.submitted:
        return
    attempt.score = sum((Decimal(item["marks"]) for i, item in enumerate(attempt.exam.questions)
                         if attempt.answers.get(str(i)) == item["correct"]), Decimal(0))
    attempt.submitted = min(now, attempt.deadline)
    attempt.save(update_fields=["answers", "score", "submitted"])


def result(attempt):
    return {"score": attempt.score, "submitted": attempt.submitted, "deadline": attempt.deadline,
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
            return Response({"data": bank(user, assignment)})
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
        papers = list(exams.defer("questions"))
        keys = [(r.paper.academic_year_id, r.paper.course_id, r.paper.class_group_id,
                 r.paper.semester_id, r.subject_id) for r in papers]
        labels = class_labels(user.og_code, keys)
        for exam, key in zip(papers, keys):
            paper = exam.paper
            data.append(dict(id=exam.id, name=paper.name, mode=paper.question_type,
                label=labels[key],
                college=colleges.get(paper.college), minutes=paper.time_to_solve, total=paper.total_marks,
                count=paper.no_of_questions, opens=exam.opens, closes=exam.closes, attempt=mine.get(exam.pk)))
        return Response({"data": data, "now": now, "student": self.student,
            "needs_college": bool(current_scope() and not current_college()),
            "allocations": [] if self.student else allocations(user)})

    @transaction.atomic
    def post(self, request):
        user = request.user
        if not self.student:
            fields = Publish(data=request.data)
            fields.is_valid(raise_exception=True)
            values = fields.validated_data
            row = allocation_rows(user).filter(pk=values["allocation"]).first()
            if not row:
                raise PermissionDenied("Choose a teaching assignment in the selected college.")
            questions = values["questions"]
            paper = ExamSet.all_sets.create(og_code=user.og_code, createdBy=str(user.pk), college=row.college_id,
                academic_year_id=row.academic_year_id, course_id=row.course_id, course=row.course_id,
                class_group_id=row.class_id, semester_id=row.semester_id, name=values["name"],
                question_type=values["mode"], exam_type="ONLINE_MCQ", status="PUBLISHED",
                time_to_solve=values["minutes"], no_of_questions=len(questions), no_of_sets=1,
                total_marks=sum(Decimal(q["marks"]) for q in questions))
            exam = OnlineExam.objects.create(paper=paper, subject_id=row.subject_id, questions=questions,
                                             opens=values["opens"], closes=values["closes"])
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
        if action in ("save", "submit"):
            answers = s.DictField(child=s.IntegerField(min_value=1, max_value=6)).run_validation(request.data.get("answers"))
            for index, answer in answers.items():
                if (not index.isdecimal() or len(index) > 3 or str(int(index)) != index
                        or int(index) >= len(exam.questions) or answer > len(exam.questions[int(index)]["options"])):
                    raise ValidationError({"msg": "Invalid answer."})
            attempt.answers = answers
            if action == "submit":
                finish(attempt, now)
            else:
                attempt.save(update_fields=["answers"])
        data = {"attempt": result(attempt), "now": now}
        if action == "start":
            data.update(answers=attempt.answers, questions=[{k: q[k] for k in ("text", "options", "marks")}
                                                         for q in exam.questions])
        return Response(data)
