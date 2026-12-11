from django.db import models
from helpers.models import CollegeRecord, TrackingModel


class FeedbackCategory(TrackingModel):
    name = models.CharField(max_length=255)
    status = models.BooleanField(default=False)
    og_code = models.CharField(max_length=150, null=True, blank=True)


class FeedbackSubCategory(TrackingModel):
    name = models.CharField(max_length=255)
    parent_feedback_category = models.BigIntegerField(null=True, blank=True, db_index=True)
    status = models.BooleanField(default=False)
    og_code = models.CharField(max_length=150, null=True, blank=True)


class FeedbackForm(TrackingModel):
    name = models.CharField(max_length=255)
    add_note = models.TextField(blank=True)
    category_name = models.CharField(max_length=255)
    rating_type = models.CharField(max_length=50)
    question = models.TextField(null=True, blank=True)
    upload_img = models.TextField(null=True, blank=True)
    email = models.EmailField(null=True, blank=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)


class FeedbackActivation(TrackingModel):
    course = models.CharField(max_length=255, db_index=True)
    college = models.CharField(max_length=255, null=True, blank=True)
    schedule = models.CharField(max_length=255, null=True, blank=True, db_index=True)
    class_group_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    candidate_feedbackform = models.TextField(null=True, blank=True)
    faculty_feedbackform = models.TextField(null=True, blank=True)
    college_feedbackform = models.TextField(null=True, blank=True)
    send_via = models.CharField(max_length=50, null=True, blank=True)
    certification_choice = models.BooleanField(default=False)
    og_code = models.CharField(max_length=150, null=True, blank=True)


class FeedbackQuestion(TrackingModel):
    feedback_form_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    question = models.TextField(null=True, blank=True)
    upload_img = models.TextField(null=True, blank=True)
    sequence_number = models.PositiveIntegerField(default=1)
    og_code = models.CharField(max_length=150, null=True, blank=True)


class FeedbackResponse(TrackingModel):
    feedback_activation_id = models.BigIntegerField(db_index=True)
    feedback_question_id = models.BigIntegerField(db_index=True)
    respondent_type = models.CharField(max_length=30, db_index=True)
    respondent_id = models.CharField(max_length=255, db_index=True)
    rating_value = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    response_text = models.TextField(null=True, blank=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)


class StudentFeedback(CollegeRecord):
    og_code = models.CharField(max_length=150, db_index=True)
    student_id = models.UUIDField(db_index=True)
    course_id = models.CharField(max_length=255, blank=True, default="")
    academic_year_id = models.CharField(max_length=255, blank=True, default="")
    category = models.CharField(max_length=12)
    faculty_id = models.UUIDField(null=True, blank=True)
    rating = models.PositiveSmallIntegerField()
    comments = models.TextField(blank=True)
