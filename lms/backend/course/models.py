from django.db import models
from helpers.models import CollegeRecord, OrganizationCatalogRecord, TrackingModel

class Subject(OrganizationCatalogRecord):
    SUBJECT_TYPE_CHOICES = (
        ("THEORY", "Theory"),
        ("PRACTICAL", "Practical"),
        ("THEORY_PRACTICAL", "Theory + Practical"),
        ("PROJECT", "Project"),
        ("ELECTIVE", "Elective"),
        ("LAB", "Lab"),
    )

    subject_code = models.CharField(max_length=100, db_index=True)
    subject_name = models.CharField(max_length=255)
    short_name = models.CharField(max_length=100, null=True, blank=True)

    # course_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    subject_type = models.CharField(
        max_length=30,
        choices=SUBJECT_TYPE_CHOICES,
        default="THEORY",
        db_index=True,
    )

    theory_credits = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    practical_credits = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    total_credits = models.DecimalField(max_digits=5, decimal_places=2, default=0)

    theory_marks = models.PositiveIntegerField(default=0)
    practical_marks = models.PositiveIntegerField(default=0)
    internal_marks = models.PositiveIntegerField(default=0)
    total_marks = models.PositiveIntegerField(default=0)

    description = models.TextField(null=True, blank=True)
    status = models.BooleanField(default=True, db_index=True)

    og_code = models.CharField(max_length=150, null=True, blank=True)


    def __str__(self):
        return f"{self.subject_code} - {self.subject_name}"

class Course(OrganizationCatalogRecord):
    COURSE_TYPE_CHOICES = (
        ("THEORY", "Theory"),
        ("PRACTICAL", "Practical"),
        ("PROJECT", "Project"),
        ("ELECTIVE", "Elective"),
        ("THEORY+PRACTICAL", "Theory + Practical"),
    )

    course_name = models.CharField(max_length=255, null=True, blank=True)
    course_code = models.CharField(max_length=100, null=True, blank=True, db_index=True)
    pricing = models.CharField(max_length=12, null=True, blank=True)
    description = models.TextField(default="", blank=True)
    course_status = models.CharField(max_length=50, default='Pending')
    languages = models.JSONField(default=list, blank=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)
    department_id = models.BigIntegerField(null=True, blank=True, db_index=True)

    category_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    sub_category_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    course_type = models.CharField( max_length=30, choices=COURSE_TYPE_CHOICES, default="THEORY", db_index=True    )
    semester_count = models.BigIntegerField(null=True, blank=True, db_index=True)
    semester_per_year = models.BigIntegerField(null=True, blank=True, db_index=True)
    duration = models.CharField(max_length=100, null=True, blank=True)

class CourseSubjects(CollegeRecord):
    course_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    class_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    semester_no = models.BigIntegerField(null=True, blank=True, db_index=True)
    subject_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)
class CourseClass(CollegeRecord):
    course_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    class_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    max_enrollment = models.PositiveIntegerField(null=True, blank=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)



class StudentSubjectAllocation(CollegeRecord):
    course_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    class_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    academic_year_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    semester_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    subject_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    student_id = models.CharField(max_length=255, null=True, blank=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)



class StudyMaterial(CollegeRecord):
    VISIBILITY_CHOICES = (
        ("ALL", "All"),
        ("FACULTY", "Faculty"),
        ("STUDENT", "Student"),
        ("CLASS", "Specific Class"),
    )

    # Organization / college scope
    og_code = models.CharField(max_length=150, db_index=True)

    # Academic context
    academic_year_id = models.BigIntegerField(db_index=True)
    course_id = models.BigIntegerField(db_index=True)
    class_id = models.BigIntegerField(db_index=True)
    semester_id = models.BigIntegerField(db_index=True)
    subject_id = models.BigIntegerField(db_index=True)

    # Actual executed lecture entry, rather than only a timetable slot
    lecture_entry_id = models.BigIntegerField(db_index=True,null=True, blank=True)

    lesson_plan_id = models.BigIntegerField(db_index=True)
    lesson_plan_unit_id = models.BigIntegerField(db_index=True)

    title = models.CharField(max_length=255)
    description = models.TextField(default="", blank=True)

    # Keep the same ID type used by your faculty/user model.
    # CharField supports UUIDs if your existing users use them.
    faculty_id = models.CharField(max_length=255, db_index=True)

    visibility = models.CharField(
        max_length=20,
        choices=VISIBILITY_CHOICES,
        default="CLASS",
    )

    is_published = models.BooleanField(default=False)
    published_at = models.DateTimeField(null=True, blank=True)



class StudyMaterialItem(CollegeRecord):
    MATERIAL_TYPE_CHOICES = (
        ("FILE", "Uploaded File"),
        ("TEXT", "Text Notes"),
        ("LINK", "External Link"),
    )

    FILE_CATEGORY_CHOICES = (
        ("PDF", "PDF"),
        ("WORD", "Word Document"),
        ("EXCEL", "Excel Spreadsheet"),
        ("PRESENTATION", "Presentation"),
        ("VIDEO", "Video"),
        ("IMAGE", "Image"),
        ("AUDIO", "Audio"),
        ("OTHER", "Other"),
    )

    study_material_id = models.BigIntegerField(db_index=True)

    material_label = models.CharField(max_length=255)

    material_type = models.CharField(
        max_length=10,
        choices=MATERIAL_TYPE_CHOICES,
        db_index=True,
    )

    # Populated for FILE materials
    file_category = models.CharField(
        max_length=20,
        choices=FILE_CATEGORY_CHOICES,
        default="",
        blank=True,
    )

    # Storage key/path if uploads are handled by your existing upload API
    material_file = models.FileField(
        upload_to="study_materials/%Y/%m/",
        max_length=500,
        blank=True,
    )

    original_file_name = models.CharField(
        max_length=255,
        default="",
        blank=True,
    )
    mime_type = models.CharField(max_length=150, default="", blank=True)
    file_size_bytes = models.PositiveBigIntegerField(null=True, blank=True)

    # Populated for TEXT materials
    material_text = models.TextField(default="", blank=True)

    # Populated for LINK materials
    material_link = models.URLField(max_length=2048, default="", blank=True)

    language_id = models.BigIntegerField(null=True, blank=True)

    uploaded_by = models.CharField(max_length=255, db_index=True)
    display_order = models.PositiveIntegerField(default=0)





class FacultyCourseAllocation(CollegeRecord):
    academic_year_id = models.BigIntegerField(db_index=True)
    faculty_id = models.CharField(max_length=255, db_index=True)
    course_id = models.BigIntegerField(db_index=True)
    semester_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    class_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    subject_id = models.BigIntegerField(db_index=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)












class LessonPlan(CollegeRecord):
    STATUS_CHOICES = (
        ("PENDING", "PENDING"),
        ("INCOMPLETE", "INCOMPLETE"),
        ("COMPLETE", "COMPLETE"),
    )
    academic_year_id = models.BigIntegerField(db_index=True)
    course_id = models.BigIntegerField(db_index=True)
    class_id = models.BigIntegerField(db_index=True)
    semester_id = models.BigIntegerField(db_index=True)
    subject_id = models.BigIntegerField(db_index=True)

    title = models.CharField(max_length=255)
    teaching_methodology = models.TextField(null=True, blank=True)

    prepared_by = models.CharField(max_length=255, db_index=True)
    approved_by = models.CharField(max_length=255, null=True, blank=True)

    objectives = models.TextField(null=True, blank=True)
    references = models.TextField(null=True, blank=True)

    total_planned_lectures = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=30, default="PENDING",choices=STATUS_CHOICES, db_index=True)

    approved_at = models.DateTimeField(null=True, blank=True)
    approval_remarks = models.TextField(null=True, blank=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)




class LessonPlanUnit(CollegeRecord):
    STATUS_CHOICES = (
            ("PENDING", "PENDING"),
            ("INCOMPLETE", "INCOMPLETE"),
            ("COMPLETE", "COMPLETE"),
        )
    lesson_plan_id = models.BigIntegerField(db_index=True)
    unit_number = models.PositiveIntegerField()
    unit_title = models.CharField(max_length=255)
    topics = models.TextField()
    planned_lectures = models.PositiveIntegerField(default=0)
    completed_lectures = models.DecimalField(max_digits=5,decimal_places=1,default=0)#total actual lecture required to complete this unit

    planned_start_date = models.DateField(null=True, blank=True)
    planned_end_date = models.DateField(null=True, blank=True)

    reference = models.TextField(null=True, blank=True)
    teaching_method = models.TextField(null=True, blank=True)
    co_mapping = models.CharField(max_length=255, null=True, blank=True)
    
    remarks = models.TextField(null=True, blank=True)
    status = models.CharField(max_length=30, default="PENDING",choices=STATUS_CHOICES, db_index=True)

    sequence_number = models.PositiveIntegerField(default=1)
    og_code = models.CharField(max_length=150, null=True, blank=True)



class LessonPlanExecution(CollegeRecord):
    lesson_plan_id = models.BigIntegerField(db_index=True)
    lesson_plan_unit_id = models.BigIntegerField(db_index=True)
    lecture_entry_id = models.BigIntegerField(null=True,blank=True,db_index=True) #LectureEntry

    executed_on = models.DateField(db_index=True)
    lecture_count = models.DecimalField(max_digits=4,decimal_places=1,default=1)

    topics_covered = models.TextField()
    remarks = models.TextField(null=True, blank=True)

    completed_by = models.CharField(max_length=255, db_index=True)
    og_code = models.CharField(max_length=150, null=True, blank=True)


class ElectronicResource(CollegeRecord):
    CATEGORIES = (
        ("BOOK", "Book"), ("JOURNAL", "Journal"), ("DATABASE", "Database"),
        ("COURSE", "Online course"), ("WEBSITE", "Website"), ("OTHER", "Other"),
    )

    og_code = models.CharField(max_length=150, db_index=True)
    title = models.CharField(max_length=255)
    category = models.CharField(max_length=20, choices=CATEGORIES)
    author = models.CharField(max_length=255, blank=True)
    publisher = models.CharField(max_length=255, blank=True)
    description = models.TextField(blank=True)
    url = models.URLField(max_length=1000, blank=True)
    is_published = models.BooleanField(default=True)
