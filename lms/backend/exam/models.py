from django.db import models
from helpers.models import TrackingModel


class LegacyExamManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().exclude(exam_type="ONLINE_MCQ")


class ExamSet(TrackingModel):
    # Legacy endpoints have a different candidate submission and grading contract.
    objects = LegacyExamManager()
    all_sets = models.Manager()
    name = models.CharField(max_length=255)
    course = models.BigIntegerField(null=True, db_index=True)
    time_to_solve = models.PositiveIntegerField(default=0)
    difficulty_level = models.CharField(max_length=50, null=True)
    question_type = models.CharField(max_length=50, null=True)
    exam_mode = models.BigIntegerField(null=True)
    total_marks = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    passing_marks = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    description = models.TextField(null=True)
    no_of_questions = models.PositiveIntegerField(default=0)
    no_of_sets = models.PositiveIntegerField(default=0)
    module_list = models.TextField(null=True)
    college = models.CharField(max_length=255, null=True, blank=True)
    easy_questions_percentage = models.PositiveIntegerField(default=0)
    medium_questions_percentage = models.PositiveIntegerField(default=0)
    hard_questions_percentage = models.PositiveIntegerField(default=0)

    # College exam scope
    academic_year_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    course_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    semester_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    class_group_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    exam_type = models.CharField(max_length=30, null=True, blank=True, db_index=True)
    status = models.CharField(max_length=30, default="DRAFT", db_index=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)

class QuestionExamSet(TrackingModel):
    exam_id = models.BigIntegerField(null=True, db_index=True)
    question_id = models.JSONField(default=list, blank=True)
    set_number = models.CharField(max_length=50, null=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)

class ScheduleExam(TrackingModel):
    college = models.CharField(max_length=255, null=True, blank=True)
    course = models.BigIntegerField(null=True, db_index=True)
    schedule = models.BigIntegerField(null=True, db_index=True)
    exam_set = models.BigIntegerField(null=True, db_index=True)
    exam_mode = models.BigIntegerField(null=True)
    mandatory_questions = models.PositiveIntegerField(default=0)
    total_marks = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    passing_marks = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    exam_duration = models.PositiveIntegerField(default=0)
    start_time = models.CharField(max_length=255, null=True, blank=True)
    end_time = models.CharField(max_length=255, null=True, blank=True)
    schedule_exam_date = models.DateField(null=True, db_index=True)
    exam_note = models.TextField(null=True)
    attempt = models.PositiveIntegerField(default=1)
    og_code = models.CharField(max_length=150, null=True, blank=True)


class ExamCandidateSetRelation(TrackingModel):
    exam_schedule_id = models.BigIntegerField(null=True, db_index=True)
    exam_id = models.BigIntegerField(null=True, db_index=True)
    exam_set = models.BigIntegerField(null=True, db_index=True)
    candidate_id = models.CharField(max_length=255, db_index=True)
    exam_link = models.TextField(null=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)


class ExamCandidateResult(TrackingModel):
    exam_schedule_id = models.BigIntegerField(null=True, db_index=True)
    exam_id = models.BigIntegerField(null=True, db_index=True)
    exam_set = models.BigIntegerField(null=True, db_index=True)
    candidate_id = models.CharField(max_length=255, null=True, db_index=True)
    start_created_time = models.DateTimeField(null=True, blank=True)
    end_created_time = models.DateTimeField(null=True, blank=True)
    all_data = models.JSONField(default=dict, blank=True)
    marks_obtained = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    is_passed = models.BooleanField(default=False)
    grade = models.CharField(max_length=20, null=True, blank=True)
    certificate_link = models.TextField(default="", blank=True)
    final_submit = models.BooleanField(default=False)
    is_verified = models.BooleanField(default=False)
    verified_by = models.CharField(max_length=255, null=True, blank=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)



class ExamCandidateResultAnswer(TrackingModel):
    exam_candidate_result_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    question_data = models.JSONField(default=dict, blank=True)
    question_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    candidate_option_id = models.BigIntegerField(null=True, blank=True)
    candidate_option_answer = models.TextField(null=True, blank=True)
    mark_for_review = models.BooleanField(default=False)
    correct_answer_option = models.BigIntegerField(null=True, blank=True)
    marks = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    og_code = models.CharField(max_length=150, null=True, blank=True)


class CertificateTemplateMaster(TrackingModel):
    tc_id = models.CharField(max_length=255, null=True, blank=True)
    tc_name = models.CharField(max_length=255, null=True, blank=True)
    template_name = models.CharField(max_length=255)
    language = models.CharField(max_length=255, default="English")
    tc_logo = models.TextField(null=True)
    email = models.EmailField(null=True)
    mobilenumber = models.CharField(max_length=20, null=True)
    address_line_one = models.TextField(null=True, blank=True)
    address_line_two = models.TextField(null=True, blank=True)
    country = models.TextField(null=True, blank=True)
    state = models.CharField(max_length=150, null=True, blank=True)
    city = models.CharField(max_length=150, null=True, blank=True)
    pincode = models.CharField(max_length=20, null=True, blank=True)
    auth_sign = models.TextField(null=True)
    auth_person_name = models.CharField(max_length=150, null=True, blank=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)


class MockExamQuestionSet(TrackingModel):
    question_id = models.JSONField(default=list, blank=True)
    set_number = models.CharField(max_length=255, null=True)
    difficulty_level = models.CharField(max_length=255, null=True)
    course = models.BigIntegerField(null=True, db_index=True)
    exam_schedule_id = models.BigIntegerField(null=True, db_index=True)
    exam_id = models.BigIntegerField(null=True, db_index=True)
    college = models.CharField(max_length=255, null=True, blank=True)
    no_of_questions = models.PositiveIntegerField(default=0)
    exam_duration = models.PositiveIntegerField(default=0)
    mandatory_questions = models.PositiveIntegerField(default=0)
    og_code = models.CharField(max_length=150, null=True, blank=True)


class MockExamCandidateResult(TrackingModel):
    exam_schedule_id = models.BigIntegerField(null=True, db_index=True)
    exam_id = models.BigIntegerField(null=True, db_index=True)
    mock_exam_set = models.BigIntegerField(null=True, db_index=True)
    candidate_id = models.CharField(max_length=255, null=True, db_index=True)
    start_created_time = models.DateTimeField(null=True, blank=True)
    end_created_time = models.DateTimeField(null=True, blank=True)
    all_data = models.JSONField(default=dict, blank=True)
    marks_obtained = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    is_passed = models.BooleanField(default=False)
    final_submit = models.BooleanField(default=False)
    og_code = models.CharField(max_length=150, null=True, blank=True)


class MockExamCandidateResultAnswer(TrackingModel):
    mock_exam_candidate_result_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    question_data = models.JSONField(default=dict, blank=True)
    question_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    candidate_option_id = models.BigIntegerField(null=True, blank=True)
    candidate_option_answer = models.TextField(null=True, blank=True)
    mark_for_review = models.BooleanField(default=False)
    correct_answer_option = models.BigIntegerField(null=True, blank=True)
    marks = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    og_code = models.CharField(max_length=150, null=True, blank=True)


class OnlineExam(models.Model):
    mandatory = models.PositiveIntegerField(default=0)
    paper = models.OneToOneField(ExamSet, on_delete=models.PROTECT)
    subject_id = models.BigIntegerField()
    opens = models.DateTimeField()
    closes = models.DateTimeField()
    # Freeze prompts, marks and keys at publication, independent of later question bank edits.
    questions = models.JSONField()


class OnlineAttempt(models.Model):
    exam = models.ForeignKey(OnlineExam, on_delete=models.PROTECT, related_name="attempts")
    student_id = models.UUIDField()
    started = models.DateTimeField()
    deadline = models.DateTimeField()
    submitted = models.DateTimeField(null=True)
    answers = models.JSONField(default=dict)
    score = models.DecimalField(max_digits=8, decimal_places=2, null=True)

    class Meta:
        unique_together = (("exam", "student_id"),)


class SavedPaper(models.Model):
    minutes = models.PositiveIntegerField(default=0)
    mandatory = models.PositiveIntegerField(default=0)
    passing = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    owner_id = models.UUIDField(db_index=True)
    og_code = models.CharField(max_length=150)
    college_id = models.CharField(max_length=255, null=True)
    course_id = models.BigIntegerField()
    subject_id = models.BigIntegerField()
    name = models.CharField(max_length=255)
    questions = models.JSONField()
