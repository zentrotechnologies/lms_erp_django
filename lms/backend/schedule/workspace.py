from datetime import date, timedelta

from django.db.models import Q
from django.utils import timezone
from rest_framework.response import Response

from adminauth.portal import PortalView, is_teaching_staff
from course.models import Course, Subject
from master.models import ClassGroup, Semester

from attendance.models import LeaveAdjacentLecture
from .models import LectureEntry, TimetableSlot, TimetableTemplate


class MyTimetable(PortalView):
    def get(self, request):
        if not is_teaching_staff(request.user):
            return Response({"n": 0, "msg": "My Timetable is available to teaching faculty."}, status=403)
        try:
            reference_date = date.fromisoformat(request.query_params.get("date") or timezone.localdate().isoformat())
        except ValueError:
            return Response({"n": 0, "msg": "Enter a valid timetable date."}, status=400)
        monday = reference_date - timedelta(days=reference_date.weekday())
        dates = [monday + timedelta(days=offset) for offset in range(7)]
        org = request.user.og_code
        faculty = str(request.user.id)
        templates = TimetableTemplate.objects.filter(
            Q(effective_from__isnull=True) | Q(effective_from__lte=dates[-1]),
            Q(effective_to__isnull=True) | Q(effective_to__gte=dates[0]),
            isActive=True, og_code=org,
        ).in_bulk()
        covers = dict(((slot, day), substitute) for slot, day, substitute in LeaveAdjacentLecture.objects.filter(
            og_code=org, lecture_date__range=(dates[0], dates[-1]), status="RESCHEDULED", isActive=True,
        ).values_list("slot_id", "lecture_date", "adjacent_faculty_id"))
        covered_ids = {slot for (slot, _), substitute in covers.items() if substitute == faculty}
        slots = list(TimetableSlot.objects.filter(
            Q(faculty_id=faculty) | Q(pk__in=covered_ids), timetable_template_id__in=templates,
            og_code=org, isActive=True, day_of_week__lte=6,
        ).exclude(subject_id__in=["", None]).order_by("day_of_week", "start_time", "period_number", "id"))
        subjects = {str(key): value for key, value in Subject.objects.filter(
            pk__in={int(slot.subject_id) for slot in slots if str(slot.subject_id).isdigit()},
            og_code=org, isActive=True,
        ).values_list("id", "subject_name")}
        classes = dict(ClassGroup.objects.filter(
            pk__in={template.class_group_id for template in templates.values()}, og_code=org,
        ).values_list("id", "class_name"))
        courses = dict(Course.objects.filter(
            pk__in={template.course_id for template in templates.values()}, og_code=org,
        ).values_list("id", "course_name"))
        semesters = dict(Semester.objects.filter(
            pk__in={template.semester_id for template in templates.values()},
        ).values_list("id", "semester_name"))
        saved = dict(((slot, day), pk) for slot, day, pk in LectureEntry.objects.filter(
            timetable_slot_id__in=[slot.id for slot in slots], faculty_id=faculty, og_code=org,
            lecture_date__range=(dates[0], dates[-1]), isActive=True,
        ).values_list("timetable_slot_id", "lecture_date", "id"))
        rows = []
        for slot in slots:
            template = templates[slot.timetable_template_id]
            day = dates[slot.day_of_week]
            if covers.get((slot.id, day), str(slot.faculty_id)) != faculty:
                continue
            if ((template.effective_from and day < template.effective_from)
                    or (template.effective_to and day > template.effective_to)
                    or slot.subject_id not in subjects):
                continue
            rows.append({
                "timetable_slot_id": slot.id, "period": slot.period_number, "date": day.isoformat(),
                "start_time": slot.start_time, "end_time": slot.end_time, "type": slot.lecture_type, "room": slot.room_number,
                "academic_year_id": template.academic_year_id, "semester_id": template.semester_id,
                "course_id": template.course_id, "class_id": template.class_group_id, "subject_id": int(slot.subject_id),
                "subject": subjects[slot.subject_id], "course": courses.get(template.course_id),
                "class_name": classes.get(template.class_group_id), "semester": semesters.get(template.semester_id),
                "lecture_entry_id": saved.get((slot.id, day)),
            })
        return Response({"n": 1, "week": [day.isoformat() for day in dates], "data": rows})
