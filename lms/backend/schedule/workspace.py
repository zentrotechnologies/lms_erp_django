from datetime import date, timedelta
from uuid import UUID

from django.db.models import Q
from django.utils import timezone
from rest_framework.response import Response

from adminauth.models import UserAdmin
from adminauth.portal import PortalView, is_teaching_staff, person_name
from candidate.models import Candidate
from course.models import Course, StudentSubjectAllocation, Subject
from master.models import ClassGroup, College, Semester

from attendance.models import LeaveAdjacentLecture
from .models import LectureEntry, PracticalBatch, TimetableSlot, TimetableTemplate
from .visiting_lectures import guest_visits


class MyTimetable(PortalView):
    def get(self, request):
        student = request.user if isinstance(request.user, Candidate) else None
        if student is None and not is_teaching_staff(request.user):
            return Response({"n": 0, "msg": "My Timetable is available to students and teaching faculty."}, status=403)
        try:
            reference_date = date.fromisoformat(request.query_params.get("date") or timezone.localdate().isoformat())
            monday = reference_date - timedelta(days=reference_date.weekday())
            dates = [monday + timedelta(days=offset) for offset in range(7)]
        except (ValueError, OverflowError):
            return Response({"n": 0, "msg": "Enter a valid date within a complete timetable week."}, status=400)
        org = request.user.og_code
        faculty = str(request.user.id)
        scope = {}
        if student is not None:
            placement = {
                "academic_year_id": student.academic_year_id, "course_id": student.course_id,
                "class_group_id": student.class_group_id, "semester_id": student.semester_id,
            }
            if not all(str(value).isascii() and str(value).isdecimal() for value in placement.values()):
                return Response({"n": 1, "week": [day.isoformat() for day in dates], "data": []})
            scope = {key: int(value) for key, value in placement.items()}
        templates = TimetableTemplate.objects.filter(
            Q(effective_from__isnull=True) | Q(effective_from__lte=dates[-1]),
            Q(effective_to__isnull=True) | Q(effective_to__gte=dates[0]),
            isActive=True, og_code=org, **scope,
        ).in_bulk()
        from .leave_cover import teacher_filter
        from .models import BatchTeacher
        adjustments = list(LeaveAdjacentLecture.objects.filter(
            Q(status="RESCHEDULED") | Q(status="ACCEPTED", adjacent_faculty_id=faculty if student is None else ""),
            og_code=org, lecture_date__range=(dates[0], dates[-1]), isActive=True,
        ))
        tentative = {(row.slot_id, row.lecture_date) for row in adjustments if row.status == "ACCEPTED"}
        covers = {(row.slot_id, row.lecture_date): row.adjacent_faculty_id for row in adjustments}
        replacements = {(row.slot_id, row.lecture_date): str(row.subject_id) for row in adjustments if row.subject_id}
        absent = {(row.slot_id, row.lecture_date, row.primary_faculty_id) for row in adjustments}
        covered_ids = {slot for (slot, _), substitute in covers.items() if substitute == faculty}
        visibility = teacher_filter(faculty) | Q(pk__in=covered_ids)
        batches = {}
        if student is not None:
            class_scope = {**scope, "class_id": scope["class_group_id"]}
            del class_scope["class_group_id"]
            subject_ids = StudentSubjectAllocation.objects.filter(
                **class_scope, student_id=faculty, og_code=org, isActive=True, subject_id__isnull=False,
            ).values_list("subject_id", flat=True)
            batches = {batch.id: batch.name for batch in PracticalBatch.objects.filter(
                **class_scope, og_code=org, isActive=True,
            ) if faculty in batch.student_ids}
            visibility = Q(subject_id__in=[str(id_) for id_ in subject_ids]) & (
                Q(batch_id__isnull=True) | Q(batch_id__in=batches)
            )
        slots = list(TimetableSlot.objects.filter(
            visibility, timetable_template_id__in=templates,
            og_code=org, isActive=True, day_of_week__lte=6,
        ).exclude(subject_id__in=["", None]).order_by("day_of_week", "start_time", "period_number", "id"))
        visits = guest_visits(org, dates[0], dates[-1]).filter(
            Q(host_college_id__in={row.college_id for row in templates.values()}) | Q(faculty_id=faculty if student is None else "")
        )
        by_slot_day = {(item.slot_id, item.lecture_date): item for item in visits}
        if student is None:
            own_guest_slots = {item.slot_id for item in by_slot_day.values() if item.faculty_id == faculty}
            extra = list(TimetableSlot._base_manager.filter(pk__in=own_guest_slots, og_code=org, isActive=True))
            templates.update(TimetableTemplate._base_manager.filter(
                pk__in={slot.timetable_template_id for slot in extra}, og_code=org, isActive=True,
            ).in_bulk())
            known = {slot.pk for slot in slots}
            slots.extend(slot for slot in extra if slot.pk not in known and slot.timetable_template_id in templates)
        colleges = {str(key): name for key, name in College.objects.filter(og_code=org).values_list("id", "college_name")}
        teams = {}
        for pk, member in BatchTeacher.objects.filter(slot_id__in=[slot.id for slot in slots]).values_list("slot_id", "faculty_id"):
            teams.setdefault(pk, set()).add(member)
        subjects = {str(key): value for key, value in Subject.objects.filter(
            pk__in={int(slot.subject_id) for slot in slots if str(slot.subject_id).isdigit()} | {int(value) for value in replacements.values()},
            og_code=org, isActive=True,
        ).values_list("id", "subject_name")}
        classes = dict(ClassGroup._base_manager.filter(
            pk__in={template.class_group_id for template in templates.values()}, og_code=org,
        ).values_list("id", "class_name"))
        courses = dict(Course.objects.filter(
            pk__in={template.course_id for template in templates.values()}, og_code=org,
        ).values_list("id", "course_name"))
        semesters = dict(Semester.objects.filter(
            pk__in={template.semester_id for template in templates.values()},
        ).values_list("id", "semester_name"))
        saved = dict(((slot, day), pk) for slot, day, pk in LectureEntry._base_manager.filter(
            timetable_slot_id__in=[slot.id for slot in slots], faculty_id=faculty, og_code=org,
            lecture_date__range=(dates[0], dates[-1]), isActive=True,
        ).values_list("timetable_slot_id", "lecture_date", "id"))
        lecturers = {}
        if student is not None:
            staff_ids = {slot.faculty_id for slot in slots} | set().union(*teams.values()) | set(covers.values()) | {item.faculty_id for item in by_slot_day.values()}
            lecturer_ids = []
            for key in staff_ids:
                try:
                    lecturer_ids.append(UUID(str(key)))
                except ValueError:
                    continue
            lecturers = {str(user.id): person_name(user) for user in UserAdmin._base_manager.filter(pk__in=lecturer_ids, og_code=org)}
        rows = []
        for slot in slots:
            template = templates[slot.timetable_template_id]
            day = dates[slot.day_of_week]
            guest = by_slot_day.get((slot.id, day))
            lecturer = guest.faculty_id if guest else covers.get((slot.id, day), str(slot.faculty_id))
            members = {str(slot.faculty_id)} | teams.get(slot.id, set())
            members = {member for member in members if (slot.id, day, member) not in absent}
            members.add(lecturer)
            if guest:
                members = {lecturer}
            subject = replacements.get((slot.id, day), slot.subject_id)
            if student is None and faculty not in members:
                continue
            if ((template.effective_from and day < template.effective_from)
                    or (template.effective_to and day > template.effective_to)
                    or subject not in subjects):
                continue
            rows.append({
                "pending_approval": (slot.id, day) in tentative,
                "timetable_slot_id": slot.id, "period": slot.period_number, "date": day.isoformat(),
                "start_time": slot.start_time, "end_time": slot.end_time, "type": slot.lecture_type, "room": slot.room_number,
                "academic_year_id": template.academic_year_id, "semester_id": template.semester_id,
                "course_id": template.course_id, "class_id": template.class_group_id, "subject_id": int(subject),
                "subject": subjects[subject], "course": courses.get(template.course_id),
                "class_name": classes.get(template.class_group_id), "semester": semesters.get(template.semester_id),
                "lecture_entry_id": saved.get((slot.id, day)),
                "lecturer": ", ".join(sorted(lecturers[key] for key in members if lecturers.get(key))) or None, "batch": batches.get(slot.batch_id),
                "guest_assignment_id": guest.id if guest else None,
                "host_college": colleges.get(guest.host_college_id) if guest else None,
            })
        return Response({"n": 1, "week": [day.isoformat() for day in dates], "data": rows})
