from django.db import models
from helpers.models import CollegeRecord, OrganizationCatalogRecord, TrackingModel


class Schedule(TrackingModel):
    # Existing class retained but M2M relations replaced by mapping tables.
    branch_id = models.CharField(max_length=255, null=True, blank=True, db_index=True)
    faculty_id = models.CharField(max_length=255, null=True, blank=True, db_index=True)
    faculty2_id = models.CharField(max_length=255, null=True, blank=True, db_index=True)
    academic_year_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    class_group_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    start_time = models.CharField(max_length=255, null=True, blank=True)
    end_time = models.CharField(max_length=255, null=True, blank=True)
    max_capacity = models.PositiveIntegerField(default=0)
    mode = models.CharField(max_length=50, null=True, blank=True)
    schedulename = models.CharField(max_length=255, null=True, blank=True)
    action_status = models.CharField(max_length=50, default="Approved", db_index=True)
    decline_reason = models.TextField(null=True, blank=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)

class ScheduleCourseMapping(TrackingModel):
    schedule_id = models.BigIntegerField(db_index=True)
    course_id = models.BigIntegerField(db_index=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)


class ScheduleCollegeMapping(TrackingModel):
    schedule_id = models.BigIntegerField(db_index=True)
    college_id = models.CharField(max_length=255, db_index=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)


class TimetableTemplate(CollegeRecord):
    template_name = models.CharField(max_length=150)
    academic_year_id = models.BigIntegerField(db_index=True)
    course_id = models.BigIntegerField(db_index=True)
    class_group_id = models.BigIntegerField(db_index=True)
    semester_id = models.BigIntegerField(db_index=True)
    effective_from = models.DateField(null=True, blank=True)
    effective_to = models.DateField(null=True, blank=True)
    is_published = models.BooleanField(default=False)
    created_by = models.CharField(max_length=255)
    og_code = models.CharField(max_length=150, null=True, blank=True)

class PracticalBatch(CollegeRecord):
    academic_year_id = models.BigIntegerField()
    course_id = models.BigIntegerField()
    class_id = models.BigIntegerField()
    semester_id = models.BigIntegerField()
    name = models.CharField(max_length=100)
    student_ids = models.JSONField(default=list)
    og_code = models.CharField(max_length=150)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=("og_code", "academic_year_id", "course_id", "class_id", "semester_id", "name"),
                name="uniq_practical_batch_name",
            ),
        ]


class TimetableSlot(CollegeRecord):
    timetable_template_id = models.BigIntegerField(db_index=True)
    period_number = models.PositiveSmallIntegerField()#lecture no
    day_of_week = models.PositiveSmallIntegerField()
    start_time =models.CharField(max_length=250, null=True, blank=True)
    end_time =models.CharField(max_length=250, null=True, blank=True)
    entry_for = models.CharField(default="lecture", max_length=50, null=True, blank=True)
    lecture_type = models.CharField(max_length=30, default="THEORY")
    subject_id = models.CharField(max_length=30, null=True, blank=True)
    faculty_id = models.CharField(max_length=255, db_index=True)
    room_number = models.CharField(max_length=50, null=True, blank=True)
    batch_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    
    og_code = models.CharField(max_length=150, null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["timetable_template_id", "day_of_week", "period_number"],
                name="uniq_timetable_period",
            )
        ]




class LectureEntry(CollegeRecord):
    academic_year_id = models.BigIntegerField(db_index=True)
    course_id = models.BigIntegerField(db_index=True)
    class_id = models.BigIntegerField(db_index=True)
    semester_id = models.BigIntegerField(db_index=True)
    faculty_id = models.CharField(max_length=255, db_index=True)
    
    timetable_slot_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    lecture_date = models.DateField(db_index=True)
    
    start_time =models.CharField(max_length=250, null=True, blank=True)
    end_time =models.CharField(max_length=250, null=True, blank=True)
    
    teaching_method = models.CharField(max_length=150, null=True, blank=True)
    
    lecture_status = models.CharField(max_length=30, default="SCHEDULED", db_index=True)
    remarks = models.TextField(null=True, blank=True)
    created_by = models.CharField(max_length=255)
    og_code = models.CharField(max_length=150, null=True, blank=True)

class RescheduleLog(CollegeRecord):
    schedule_id = models.CharField(max_length=255, null=True, blank=True, db_index=True)
    old_start_date = models.DateField(null=True, blank=True)
    old_end_date = models.DateField(null=True, blank=True)
    old_start_time = models.CharField(max_length=255, null=True, blank=True)
    old_end_time = models.CharField(max_length=255, null=True, blank=True)
    new_start_date = models.DateField(null=True, blank=True)
    new_end_date = models.DateField(null=True, blank=True)
    new_start_time = models.CharField(max_length=255, null=True, blank=True)
    new_end_time = models.CharField(max_length=255, null=True, blank=True)
    reschedule_reason = models.TextField(null=True, blank=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)
class VisitingLecture(TrackingModel):
    og_code = models.CharField(max_length=150, db_index=True)
    home_college_id = models.CharField(max_length=255)
    host_college_id = models.CharField(max_length=255)
    faculty_id = models.CharField(max_length=255, db_index=True)
    slot_id = models.BigIntegerField(db_index=True)
    lecture_date = models.DateField(db_index=True)
    subject_id = models.BigIntegerField()
    start_time = models.TimeField()
    end_time = models.TimeField()
    status = models.CharField(max_length=24, default="PENDING_HOME")
    home_reviewed_by = models.CharField(max_length=255, blank=True, default="")
    home_reviewed_at = models.DateTimeField(null=True)
    override_reason = models.TextField(blank=True, default="")
    faculty_reviewed_at = models.DateTimeField(null=True)

    class Meta:
        constraints = [models.UniqueConstraint(
            fields=("og_code", "slot_id", "lecture_date"),
            condition=models.Q(isActive=True, status__in=("PENDING_HOME", "PENDING_FACULTY", "APPROVED", "CONDUCTED")),
            name="unique_open_visiting_lecture",
        )]


class BatchTeacher(models.Model):
    slot = models.ForeignKey(TimetableSlot, on_delete=models.CASCADE, related_name="additional_teachers")
    faculty_id = models.CharField(max_length=255, db_index=True)

    class Meta:
        unique_together = (("slot", "faculty_id"),)
