from django.core import signing
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from adminauth.portal import PortalView, is_portal_admin, person_name
from course.models import Course, CourseClass
from enrollments.models import Enrollments
from master.models import AcademicYear, ClassGroup, Semester

from .models import AdmissionApplication, Candidate


PREVIEW_SALT = "candidate.promotion-preview"


class PromotionScope(serializers.Serializer):
    course_id = serializers.IntegerField(min_value=1)
    source_year = serializers.IntegerField(min_value=1)
    source_class = serializers.IntegerField(min_value=1)
    target_year = serializers.IntegerField(min_value=1)
    target_class = serializers.IntegerField(min_value=1)
    target_semester = serializers.IntegerField(min_value=1)
    student_ids = serializers.ListField(child=serializers.UUIDField(), required=False, allow_empty=False)

    def validate_student_ids(self, ids):
        if len(ids) != len(set(ids)):
            raise ValidationError("Each student can be selected only once.")
        return [str(id_) for id_ in ids]


def class_semesters(group, semesters):
    ids = {str(id_) for id_ in (group.semester_ids or [])}
    return sorted(
        (semester for semester in semesters.values() if str(semester.id) in ids),
        key=lambda semester: (semester.semester_number, semester.id),
    )


def has_student_promotion(candidate_id, org):
    return Enrollments.objects.filter(candidate=str(candidate_id), og_code=org, source="PROMOTION", isActive=True).exists()


class StudentPromotion(PortalView):
    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not is_portal_admin(request.user):
            raise PermissionDenied()
        self.org = request.user.og_code

    def years(self):
        return AcademicYear.objects.filter(og_code=self.org, isActive=True, start_date__isnull=False)

    def classes(self):
        return ClassGroup.objects.filter(og_code=self.org, isActive=True, status=True)

    def courses(self):
        return Course.objects.filter(og_code=self.org, isActive=True)

    def get(self, request):
        groups = self.classes().in_bulk()
        semesters = Semester.objects.filter(isActive=True, status=True).in_bulk()
        by_course = {}
        for course_id, class_id in CourseClass.objects.filter(og_code=self.org, isActive=True).values_list("course_id", "class_id").distinct():
            group = groups.get(class_id)
            if group is None:
                continue
            by_course.setdefault(course_id, {})[class_id] = {
                "id": group.id, "label": " ".join(filter(None, [group.class_name, group.division])),
                "semesters": [{"id": item.id, "label": item.semester_name, "number": item.semester_number}
                              for item in class_semesters(group, semesters)],
            }
        return Response({"n": 1, "data": {
            "years": [{"id": item.id, "label": item.academic_year_name, "start": item.start_date}
                      for item in self.years().order_by("start_date", "id")],
            "courses": [{"id": item.id, "label": item.course_name, "classes": list(by_course[item.id].values())}
                        for item in self.courses().filter(pk__in=by_course).order_by("course_name", "id")],
        }})

    def placement(self, scope, *, lock=False):
        courses = self.courses()
        if lock:
            # Admissions and course capacity edits use this same course lock.
            courses = courses.select_for_update()
        course = courses.filter(pk=scope["course_id"]).first()
        if course is None:
            raise ValidationError("The selected course is unavailable.")
        years = self.years().in_bulk([scope["source_year"], scope["target_year"]])
        source_year, target_year = (years.get(scope[key]) for key in ("source_year", "target_year"))
        if not source_year or not target_year or target_year.start_date <= (source_year.end_date or source_year.start_date):
            raise ValidationError("Choose a target academic year that starts after the source academic year.")
        groups = self.classes().in_bulk([scope["source_class"], scope["target_class"]])
        mappings = CourseClass.objects.filter(og_code=self.org, isActive=True, course_id=course.id, class_id__in=groups)
        by_class = {mapping.class_id: mapping for mapping in mappings.order_by("-id")}
        if not {scope["source_class"], scope["target_class"]}.issubset(by_class):
            raise ValidationError("Both classes must be active and mapped to the selected course.")
        semesters = Semester.objects.filter(isActive=True, status=True).in_bulk()
        source_group, target_group = (groups[scope[key]] for key in ("source_class", "target_class"))
        before, after = (class_semesters(group, semesters) for group in (source_group, target_group))
        if not before or not after or after[0].id != scope["target_semester"] or after[0].semester_number != before[-1].semester_number + 1:
            raise ValidationError("Choose the next class and its first semester. Check the semester mappings in Class Group.")
        mapping = by_class[target_group.id]
        occupied = Candidate.objects.filter(
            isActive=True, og_code=self.org, academic_year_id=target_year.id, course_id=course.id, class_group_id=target_group.id,
        ).count()
        seats = None if mapping.max_enrollment is None else max(0, mapping.max_enrollment - occupied)
        return target_group, seats

    def roster(self, request, scope, *, selected=None, lock=False):
        students = Candidate.objects.filter(
            og_code=self.org, isActive=True, course_id=scope["course_id"],
            academic_year_id=scope["source_year"], class_group_id=scope["source_class"],
        )
        if request.user.college_id:
            students = students.filter(college_id=request.user.college_id)
        if selected is not None:
            students = students.filter(pk__in=selected)
        if lock:
            students = students.select_for_update()
        return list(students.order_by("last_name", "first_name", "id"))

    def roster_rows(self, scope, students):
        existing = set(Enrollments.objects.filter(
            candidate__in=[str(student.id) for student in students],
            og_code=self.org, academic_year_id=scope["target_year"], isActive=True,
        ).values_list("candidate", flat=True))
        rows = []
        for student in students:
            reason = ""
            if str(student.id) in existing:
                reason = "Already has an enrollment for the target academic year."
            elif (student.student_status or "").strip().lower() != "active":
                reason = "Student is not active."
            elif (student.admission_status or "").strip().lower() not in {"approved", "confirmed"}:
                reason = "Admission is not approved or confirmed."
            rows.append({"id": str(student.id), "name": person_name(student), "roll_number": student.roll_number, "reason": reason})
        return rows

    def check_selection(self, selected, rows, seats):
        if len(rows) != len(selected) or any(row["reason"] for row in rows):
            raise ValidationError("Some selected students are no longer eligible. Load the roster again.")
        if seats is not None and len(rows) > seats:
            raise ValidationError(f"Only {seats} seats are available in the target class.")

    def post(self, request):
        token = request.data.get("preview_token")
        if token:
            return self.confirm(request, token)
        payload = PromotionScope(data=request.data)
        payload.is_valid(raise_exception=True)
        scope = dict(payload.validated_data)
        selected = scope.pop("student_ids", None)
        _, seats = self.placement(scope)
        rows = self.roster_rows(scope, self.roster(request, scope, selected=selected))
        data = {"students": rows, "available_seats": seats}
        if selected is not None:
            self.check_selection(selected, rows, seats)
            data["preview_token"] = signing.dumps({"admin": str(request.user.pk), "org": self.org, "scope": scope, "ids": selected}, salt=PREVIEW_SALT)
        return Response({"n": 1, "data": data})

    @transaction.atomic
    def confirm(self, request, token):
        try:
            preview = signing.loads(token, salt=PREVIEW_SALT, max_age=30 * 60)
        except (signing.BadSignature, TypeError, AttributeError):
            raise ValidationError("The preview is invalid or expired. Preview the selected students again.")
        if preview["admin"] != str(request.user.pk) or preview["org"] != self.org:
            raise PermissionDenied()
        scope, selected = preview["scope"], preview["ids"]
        group, seats = self.placement(scope, lock=True)
        students = self.roster(request, scope, selected=selected, lock=True)
        self.check_selection(selected, self.roster_rows(scope, students), seats)
        ids = {str(student.id): student for student in students}
        source_filters = {
            "candidate__in": ids, "og_code": self.org, "course": str(scope["course_id"]),
            "academic_year_id": scope["source_year"], "class_group_id": scope["source_class"], "isActive": True,
        }
        source_enrollments = Enrollments.objects.filter(**source_filters)
        has_history = set(source_enrollments.values_list("candidate", flat=True))
        applications = {}
        for student_id, pk in AdmissionApplication.objects.filter(
            candidate_id__in=ids, og_code=self.org, isActive=True, academic_year_id=scope["source_year"],
            course_id=scope["course_id"], class_group_id=scope["source_class"],
        ).order_by("id").values_list("candidate_id", "id"):
            applications[student_id] = str(pk)

        actor = str(request.user.pk)
        now = timezone.now()
        date = timezone.localdate()
        enrollments = []
        for student_id, student in ids.items():
            common = {
                "candidate": student_id, "course": str(scope["course_id"]), "schedule": "",
                "college_id": student.college_id, "enrollments_status": "2", "og_code": self.org, "createdBy": actor,
            }
            semester = str(student.semester_id or "")
            semester_id = int(semester) if semester.isascii() and semester.isdecimal() else None
            if student_id not in has_history:
                enrollments.append(Enrollments(
                    **common, academic_year_id=scope["source_year"], class_group_id=scope["source_class"],
                    semester_id=semester_id, application_id=applications.get(student_id),
                    enrollment_date=student.admission_date, source="ADMISSION",
                ))
            elif semester_id is not None:
                source_enrollments.filter(candidate=student_id, semester_id__isnull=True).update(semester_id=semester_id)
            enrollments.append(Enrollments(
                **common, academic_year_id=scope["target_year"], class_group_id=group.id,
                semester_id=scope["target_semester"], enrollment_date=date, source="PROMOTION",
            ))
            student.academic_year_id = str(scope["target_year"])
            student.class_group_id = str(group.id)
            student.semester_id = str(scope["target_semester"])
            student.division = group.division
            student.batch = None
            student.updatedAt = now
            student.updatedBy = actor
        Enrollments.objects.bulk_create(enrollments)
        Candidate.objects.bulk_update(students, ("academic_year_id", "class_group_id", "semester_id", "division", "batch", "updatedAt", "updatedBy"))
        return Response({"n": 1, "msg": f"Promoted {len(students)} student(s).", "data": {"promoted": len(students)}})
