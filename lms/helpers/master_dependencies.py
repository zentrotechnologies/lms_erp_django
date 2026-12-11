import json

from django.apps import apps
from django.db.models import Q
from rest_framework.response import Response

from helpers.validations import encrypt_data


# These relationships use IDs stored as ordinary fields, so Django cannot discover them as foreign keys.
COMMON_RECORDS = {
    "course.StudentSubjectAllocation": "Student subject allocations",
    "course.FacultyCourseAllocation": "Staff course allocations",
    "course.LessonPlan": "Lesson plans",
    "course.StudyMaterial": "Study materials",
    "attendance.CandidateAttendance": "Student attendance",
    "schedule.LectureEntry": "Lecture register",
    "schedule.PracticalBatch": "Practical batches",
    "schedule.TimetableTemplate": "Timetable management",
}
ACADEMIC_RECORDS = {
    "candidate.Candidate": "Student records",
    "candidate.AdmissionApplication": "Student admissions",
    "enrollments.Enrollments": "Enrollments",
    "enrollments.CandidateSubjectSelection": "Enrollment subject selections",
}
REFERENCES = {
    "subject": ("subject_id", {
        **COMMON_RECORDS, **ACADEMIC_RECORDS, "course.CourseSubjects": "Course subject mappings",
        "schedule.TimetableSlot": "Timetable slots", "schedule.VisitingLecture": "Guest lectures",
        "attendance.LeaveAdjacentLecture": "Leave lecture coverage",
    }),
    "course": (("course_id", "course"), {
        **COMMON_RECORDS, **ACADEMIC_RECORDS, "course.CourseSubjects": "Course subject mappings",
        "course.CourseClass": "Course class mappings", "adminauth.CollegeCourses": "College course assignments",
        "schedule.ScheduleCourseMapping": "Schedule course mappings",
    }),
    "semester": ("semester_id", COMMON_RECORDS),
    "academicyear": ("academic_year_id", {
        **COMMON_RECORDS, **ACADEMIC_RECORDS, "schedule.Schedule": "Schedules",
        "attendance.LeaveTypeAllotment": "Leave allowances",
    }),
    "classgroup": (("class_id", "class_group_id"), {
        **COMMON_RECORDS, **ACADEMIC_RECORDS, "course.CourseSubjects": "Course subject mappings",
        "course.CourseClass": "Course class mappings", "schedule.Schedule": "Schedules",
    }),
    "department": ("department_id", {
        "course.Course": "Courses", "adminauth.UserAdmin": "Employee master",
        "candidate.Candidate": "Student records", "adminauth.CollegeCourses": "College course departments",
    }),
}


def dependency_response(request, record):
    fields, models = REFERENCES[record._meta.model_name]
    if isinstance(fields, str):
        fields = (fields,)
    locations = []
    for model_label, location in models.items():
        model = apps.get_model(model_label)
        model_fields = {field.name for field in model._meta.get_fields()}
        fields_present = model_fields.intersection(fields)
        if not fields_present:
            continue
        condition = Q()
        for field in fields_present:
            condition |= Q(**{field: record.pk})
        rows = model._base_manager.filter(condition, isActive=True)
        if "og_code" in model_fields:
            rows = rows.filter(Q(og_code=record.og_code) | Q(og_code__isnull=True) | Q(og_code=""))
        count = rows.count()
        if count:
            locations.append({"location": location, "count": count})
    kind = {"academicyear": "academic-year", "semester": "semester", "classgroup": "class",
            "department": "department"}.get(record._meta.model_name)
    if kind:
        mappings = apps.get_model("master", "CampusMasterAssignment").objects.filter(
            kind=kind, local_id=record.pk, isActive=True,
        )
        if kind != "semester":
            mappings = mappings.filter(og_code=record.og_code)
        count = mappings.count()
        if count:
            locations.append({"location": "College Master mappings", "count": count})
    if record._meta.model_name == "department" and record.hod_faculty_id:
        locations.append({"location": "Department HOD assignment", "count": 1})
    if not locations:
        return None
    summary = ", ".join(f"{item['location']} ({item['count']})" for item in locations)
    payload = {"n": 0, "msg": f"Remove these mappings before deleting: {summary}.", "data": locations}
    return Response(encrypt_data(json.dumps(payload)) if request.headers.get("encrypted") == "1" else payload)
