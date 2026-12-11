from helpers.master_dependencies import dependency_response
from schedule.leave_cover import covers_for_day
from django.shortcuts import render
import json
from rest_framework.response import Response
from rest_framework.generics import GenericAPIView
from .models import *
from adminauth.models import *
from adminauth.serializers import *
from master.models import *
from candidate.models import *
from candidate.serializers import *
from enrollments.models import *
from enrollments.serializers import *
from .serializers import *
from master.serializers import *
from lms.settings import *
from django.db.models import Case, CharField, Count, F, IntegerField, OuterRef, Q, Subquery, Value, When
from django.db.models.functions import Cast, Coalesce, Concat


def _is_course_active(status):
    return str(status or '').lower() in ('true', '1', 'active', 'approved', 't', 'yes')
from django.contrib.auth.hashers import make_password,check_password
from adminauth.jwt import *
from helpers.validations import *
from rest_framework import permissions, serializers
from django.db import transaction
from django.utils import timezone
from adminauth.views import save_file,sanitize_filename
from adminauth.portal import is_portal_admin, person_name
from adminauth.access_policy import department_courses, department_staff, has_department_menu
from uuid import UUID
from adminauth.common import convertcreationdate
from candidate.academic_roster import academic_roster_classes
from helpers.college_scope import current_college, current_scope
from adminauth.models import CollegeCourses
from candidate.jwt import CandidateJWTAuthentication
from schedule.models  import *
from schedule.serializers import *
from tablib import Dataset
from tablib.exceptions import UnsupportedFormat
# Create your views here.
from datetime import date, datetime

def course_class_limits(class_list):
    if not isinstance(class_list, list):
        raise serializers.ValidationError("Class list must be an array")
    id_field = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
    capacity_field = serializers.IntegerField(min_value=1, max_value=2**31 - 1, allow_null=True)
    limits = {}
    for row in class_list:
        if not isinstance(row, dict):
            raise serializers.ValidationError("Select a valid class")
        class_id = id_field.run_validation(row.get("class_id"))
        if class_id not in limits or "max_enrollment" in row:
            limits[class_id] = capacity_field.run_validation(row.get("max_enrollment"))
    return limits


class AddCourse(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    @transaction.atomic
    def post(self,request):

        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        data = {}
        data['course_name'] = request_data.get('course_name')
        data['department_id'] = request_data.get('department_id')
        if data['department_id'] is None or data['department_id']=='':
            response_={
                        "n": 0,
                        "msg": 'please provide department id',
                        "data":[],
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        
        data['course_code'] = request_data.get('course_code')
        data['duration'] = request_data.get('duration')
        data['category_id'] = request_data.get('category_id')
        data['sub_category_id'] = request_data.get('sub_category_id')

        data['pricing'] = request_data.get('pricing')
        data['description'] = request_data.get('description')
        data['languages'] = request_data.get('languages')

        if 'subject_list' in request_data.keys():
            subjectslist = request_data.get('subject_list')
        else:
            subjectslist = []
        if 'class_list' in request_data.keys():
            classlist = request_data.get('class_list')
        else:
            classlist = []
        try:
            limits = course_class_limits(classlist)
        except serializers.ValidationError:
            response = {"n": 0, "msg": "Enter a valid class and a positive enrollment limit, or leave the limit empty", "data": []}
            if encryped_header == "1":
                return Response(encrypt_data(json.dumps(response)))
            return Response(response)
        print("request_data",request_data)
        data['og_code'] = str(request.user.og_code)
        data['createdBy'] = str(request.user.id)
        semister_count=0

        if classlist !=[]:
            for c in classlist:
                if c['class_id'] != '':
                    class_obj=ClassGroup.objects.filter(id=c['class_id'],isActive=True,og_code=str(request.user.og_code)).first()
                    if class_obj is not None:
                        semister_count+=len(class_obj.semester_ids)
                    else:
                        semister_count+=0
                else:
                    semister_count+=0



        data['semester_count'] = semister_count
        data['semester_per_year'] = 2

        coursecode_object = Course.objects.filter(isActive=True,course_code=data['course_code'],og_code=str(request.user.og_code)).first()
        print("coursecode_object",coursecode_object)
        if coursecode_object is not None:
            response_={
                        "n": 0,
                        "msg": 'Course Code already exists',
                        "data":[],
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        print("subjectslist",subjectslist)
        serializer = CourseSerializer(data=data)
        if serializer.is_valid():
            serializer.save()
            courseid = serializer.data['id']

            if subjectslist != []:
                for m in subjectslist:
                    if m['subject_id'] != '':
                        subjectexist = CourseSubjects.objects.filter(course_id=courseid,subject_id=m['subject_id'], isActive=True, semester_no=m['semester_no'], class_id=m.get('class_id'), og_code=str(request.user.og_code)).first()
                        if subjectexist is None:
                            CourseSubjects.objects.create(course_id=courseid,subject_id=m['subject_id'], semester_no=m['semester_no'], class_id=m.get('class_id'), og_code=str(request.user.og_code))


            if classlist !=[]:
                for c in classlist:
                    if c['class_id'] != '':
                        classexist = CourseClass.objects.filter(course_id=courseid,class_id=c['class_id'],isActive=True,og_code=str(request.user.og_code)).first()
                        if classexist is None:
                            CourseClass.objects.create(course_id=courseid, class_id=c['class_id'], og_code=str(request.user.og_code),
                                                           max_enrollment=limits[int(c['class_id'])])


            response_={
                        "n": 1,
                        "msg": 'Course added successfully',
                        "data":serializer.data
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        else:
            print("error",serializer.errors)
            response_={
                        "n": 0,
                        "msg": 'Course not added',
                        "data":serializer.errors
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)

class CollegeCourseFilterList(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    pagination_class = CustomPagination

    def post(self,request):
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        course_status = request_data.get('course_status')
        is_active = request_data.get('is_active')
        filter_kwargs = {'og_code': str(request.user.og_code)}
        if is_active is not None:
            filter_kwargs['isActive'] = is_active in (True, 'true', 'True', 1, '1')
        else:
            filter_kwargs['isActive'] = True
        if course_status is not None and course_status != '':
            filter_kwargs['course_status__iexact'] = course_status



        courselistobj = Course.objects.filter(**filter_kwargs).order_by('-createdAt')
        if college := current_college():
            courselistobj = courselistobj.filter(pk__in=CollegeCourses.objects.filter(
                og_code=request.user.og_code, college_id=college, isActive=True,
            ).values('course_id'))
        if courselistobj.exists():
            page4 = self.paginate_queryset(courselistobj)
            serializer =  CourseSerializer(page4,many=True)

            creator_ids = {
                s['createdBy'] for s in serializer.data if s.get('createdBy')
            }
            user_map = {
                str(u.id): u
                for u in UserAdmin.objects.filter(id__in=creator_ids, isActive=True,og_code=str(request.user.og_code))
            }

            for s in serializer.data:
                cretby = user_map.get(str(s.get('createdBy')))
                if cretby is not None:
                    if cretby.user_type == 5:
                        addedby = str(cretby.first_name) + " " +str(cretby.last_name)
                    else:
                        addedby = cretby.name
                else:
                    addedby = ''

                s['addedby'] = addedby


            response_={
                        "n": 1,
                        "msg": 'Course list found  successfully',
                        "data":serializer.data
                    }
            if encryped_header == "1" :
                paigna=self.get_paginated_response(serializer.data)
                data_to_serialize = convert_decimals_to_float(paigna)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)

        else:
            response_={
                        "n": 0,
                        "msg": 'course not found',
                        "data":[]
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)

class CollegeCourseList(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self,request):
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        course_status = request_data.get('course_status')
        if course_status is not None and course_status != '':
            courselistobj = Course.objects.filter(course_status__iexact=course_status,isActive=True,og_code=str(request.user.og_code)).order_by('-createdAt')
        else:
            courselistobj = Course.objects.filter(isActive=True,og_code=str(request.user.og_code)).order_by('-createdAt')
        college = current_college()
        catalog = request_data.get("catalog") is True and is_portal_admin(request.user)
        if college and not catalog:
            courselistobj = courselistobj.filter(pk__in=CollegeCourses.objects.filter(
                og_code=request.user.og_code, college_id=college, isActive=True,
            ).values('course_id'))

        if courselistobj.exists():
            serializer = CustomCourseSerializer(courselistobj,many=True)
            response_ = {
                        "n": 1,
                        "msg": 'Course list found successfully',
                        "data":serializer.data
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(serializer.data)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)

        else:
            response_={
                        "n": 0,
                        "msg": 'course not found',
                        "data":[]
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)

class DeactivateCourse(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def post(self,request):
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response


        course_id=request_data.get('courseid')
        if course_id is not None or course_id !='':
            course_idobj = Course.objects.filter(id=course_id,og_code=str(request.user.og_code)).first()
            if course_idobj is not None:
                if _is_course_active(course_idobj.course_status):
                    course_idobj.course_status = 'Inactive'
                    course_idobj.save()

                    response_={
                            "n": 1,
                            "msg": 'Course deactivated successfully',
                            "data":''
                        }
                    if encryped_header == "1" :
                        data_to_serialize = convert_decimals_to_float(response_)
                        encdata = encrypt_data(json.dumps(data_to_serialize))
                        return Response(encdata,status=200)
                    else:
                        return Response(response_,status=200)
                else:
                    response_={
                        "n": 0,
                        "msg": 'Course already deactivated',
                        "data":[]
                    }
                    if encryped_header == "1" :
                        data_to_serialize = convert_decimals_to_float(response_)
                        encdata = encrypt_data(json.dumps(data_to_serialize))
                        return Response(encdata,status=200)
                    else:
                        return Response(response_,status=200)

            else:
                response_={
                        "n": 0,
                        "msg": 'Course not found',
                        "data":[]
                    }
                if encryped_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
        else:
            response_={
                    "n": 0,
                    "msg": 'Course id not provided',
                    "data":[]
                }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)

class ActivateCourse(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def post(self,request):
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response


        course_id=request_data.get('courseid')
        if course_id is not None or course_id !='':
            course_idobj = Course.objects.filter(id=course_id,og_code=str(request.user.og_code)).first()
            if course_idobj is not None:
                if not _is_course_active(course_idobj.course_status):
                    course_idobj.course_status = 'Active'
                    course_idobj.save()

                    response_={
                            "n": 1,
                            "msg": 'Course activated successfully',
                            "data":''
                        }
                    if encryped_header == "1" :
                        data_to_serialize = convert_decimals_to_float(response_)
                        encdata = encrypt_data(json.dumps(data_to_serialize))
                        return Response(encdata,status=200)
                    else:
                        return Response(response_,status=200)
                else:
                    response_={
                        "n": 0,
                        "msg": 'Course is already active',
                        "data":[]
                    }
                    if encryped_header == "1" :
                        data_to_serialize = convert_decimals_to_float(response_)
                        encdata = encrypt_data(json.dumps(data_to_serialize))
                        return Response(encdata,status=200)
                    else:
                        return Response(response_,status=200)
            else:
                response_={
                        "n": 0,
                        "msg": 'Course not found',
                        "data":[]
                    }
                if encryped_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
        else:
            response_={
                    "n": 0,
                    "msg": 'Course id not provided',
                    "data":[]
                }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)

class UpdateCourse(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    @transaction.atomic
    def post(self,request):

        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        scope = current_scope()
        manage_mappings = not scope or bool(scope.college)
        update_classes = manage_mappings and "class_list" in request_data
        update_subjects = manage_mappings and "subject_list" in request_data
        courseid = request_data.get("courseid")
        fields = ("course_name", "department_id", "course_code", "duration", "pricing", "description",
                  "languages", "category_id", "sub_category_id")
        data = {field: request_data[field] for field in fields if field in request_data}
        if data.get("department_id") in (None, ""):
            data.pop("department_id", None)
        if update_subjects:
            subjectslist = request_data.get('subject_list')
        else:
            subjectslist = []

        if update_classes:
            classlist = request_data.get('class_list')
        else:
            classlist = []
        try:
            limits = course_class_limits(classlist)
        except serializers.ValidationError:
            response = {"n": 0, "msg": "Enter a valid class and a positive enrollment limit, or leave the limit empty", "data": []}
            if encryped_header == "1":
                return Response(encrypt_data(json.dumps(response)))
            return Response(response)

        if update_classes and not scope:
            classes = ClassGroup.objects.filter(pk__in=limits, isActive=True, og_code=request.user.og_code)
            data["semester_count"] = sum(len(group.semester_ids or []) for group in classes)
            data["semester_per_year"] = 2

        courseobj = Course.objects.select_for_update().filter(id=courseid,isActive=True,og_code=str(request.user.og_code),).first()
        if courseobj is not None:
            coursecode_object = Course.objects.filter(isActive=True,course_code=data.get('course_code', courseobj.course_code),og_code=str(request.user.og_code)).exclude(id=int(courseid)).order_by('id')
            if 'course_code' in data and coursecode_object.exists():
                response_={
                            "n": 0,
                            "msg": 'Course Code already exists',
                            "data":[],
                        }
                if encryped_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)

            serializer = CourseSerializer(courseobj,data=data,partial=True)
            if serializer.is_valid():
                serializer.save()
                courseid = serializer.data['id']
                if update_subjects:
                    CourseSubjects.objects.filter(course_id=courseid,isActive=True,og_code=str(request.user.og_code)).update(isActive=False)
                    if subjectslist != []:
                        for m in subjectslist:
                            if m['subject_id'] != '':
                                subjectexist = CourseSubjects.objects.filter(course_id=courseid,subject_id=m['subject_id'], semester_no=m['semester_no'], class_id=m.get('class_id'), og_code=str(request.user.og_code)).first()
                                if subjectexist is None:
                                    CourseSubjects.objects.create(course_id=courseid,subject_id=m['subject_id'], semester_no=m['semester_no'], class_id=m.get('class_id'), og_code=str(request.user.og_code))
                                else:
                                    subjectexist.isActive=True
                                    subjectexist.save()


                if update_classes:
                    CourseClass.objects.filter(course_id=courseid,isActive=True,og_code=str(request.user.og_code)).update(isActive=False)
                    if classlist !=[]:
                        for c in classlist:
                            if c['class_id'] != '':
                                classexist = CourseClass.objects.filter(course_id=courseid,class_id=c['class_id'],og_code=str(request.user.og_code)).first()
                                if classexist is None:
                                    CourseClass.objects.create(course_id=courseid, class_id=c['class_id'], og_code=str(request.user.og_code),
                                                               max_enrollment=limits[int(c['class_id'])])
                                else:

                                    if "max_enrollment" in c:
                                        classexist.max_enrollment = limits[int(c["class_id"])]
                                    classexist.isActive=True
                                    classexist.save()



                serializer_data=serializer.data
                sub_objs=CourseSubjects.objects.filter(course_id=courseid,isActive=True,og_code=str(request.user.og_code))
                serializer_data['subjects']=CourseSubjectSerializer(sub_objs,many=True).data
                response_={
                            "n": 1,
                            "msg": 'Course Updated successfully',
                            "data":serializer_data
                        }
                if encryped_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
            else:
                field, errors = next(iter(serializer.errors.items()))
                response_={
                            "n": 0,
                            "msg": f"{field}: {errors[0]}",
                            "data":[]
                        }
                if encryped_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
        else:
            response_={
                            "n": 0,
                            "msg": 'Course not found',
                            "data":[]
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)

class DeleteCourse(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def post(self,request):

        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        data = {
            "isActive":False
        }
        courseid = request_data.get('courseid') or request_data.get('id')

        courseobj = Course.objects.filter(isActive=True,id=courseid,og_code=str(request.user.og_code)).first()
        if courseobj is not None:



            if blocked := dependency_response(request, courseobj):
                return blocked

            serializer = CourseSerializer(courseobj,data=data,partial=True)
            if serializer.is_valid():
                serializer.save()
                courseid = serializer.data['id']
                CourseSubjects.objects.filter(course_id=courseid,isActive=True,og_code=str(request.user.og_code)).update(isActive=False)



                response_={
                            "n": 1,
                            "msg": 'Course deleted successfully',
                            "data":serializer.data
                        }
                if encryped_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
            else:
                print("error",serializer.errors)
                response_={
                            "n": 0,
                            "msg": 'Course not deleted',
                            "data":[]
                        }
                if encryped_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
        else:
            response_={
                            "n": 0,
                            "msg": 'Course not found',
                            "data":[]
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)


class getCoursedetails(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def post(self,request):
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        data = {}
        courseid = request_data.get('courseid')
        if courseid is not None and courseid != '':
            courseobj = Course.objects.filter(id=courseid).first()
            if courseobj is not None:
                serializer = CourseSerializer(courseobj)
                serializer_data = serializer.data
                serializer_data['subject_mappings'] = list(CourseSubjects.objects.filter(
                    course_id=courseid, isActive=True, og_code=request.user.og_code,
                ).order_by().values('subject_id', 'semester_no', 'class_id').distinct())

                subject_ids = list(CourseSubjects.objects.filter(course_id=courseid,isActive=True,og_code=str(request.user.og_code)).values_list('subject_id',flat=True))
                subject_obj=Subject.objects.filter(id__in=subject_ids,isActive=True,og_code=str(request.user.og_code))
                if subject_obj.exists():
                    subjectser = SubjectSerializer(subject_obj,many=True)
                    serializer_data.update({
                        'subjects_list':subjectser.data
                    })
                else:
                    serializer_data.update({
                        'subjects_list':[]
                    })


                limits = dict(CourseClass.objects.filter(course_id=courseid, isActive=True, og_code=str(request.user.og_code)).values_list('class_id', 'max_enrollment'))
                class_ids = list(limits)
                print("class_ids",class_ids,courseid)
                class_obj=ClassGroup.objects.filter(id__in=class_ids,isActive=True,og_code=str(request.user.og_code))
                if class_obj.exists():
                    classser = ClassGroupSerializer(class_obj,many=True)
                    print("classser.data",classser.data)
                    serializer_data.update({
                        'classs_list': [{**row, 'max_enrollment': limits[row['id']]} for row in classser.data]
                    })
                else:
                    serializer_data.update({
                        'classs_list':[]
                    })



                lamguage_object = Languages.objects.filter(isActive=True,id__in=serializer.data['languages'])
                if lamguage_object.exists():
                    language_ser = LanguagesSerializer(lamguage_object,many=True)
                    serializer_data.update({
                        'languages_list':language_ser.data
                    })


                response_={
                                "n": 1,
                                "msg": 'Course data found successfully',
                                "data":serializer_data
                            }
                if encryped_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
            else:
                response_={
                                "n": 0,
                                "msg": 'Course not found',
                                "data":[]
                            }
                if encryped_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
        else:
            response_={
                    "n": 0,
                    "msg": 'Course id not provided',
                    "data":[]
                }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)


def _subject_response(encryped_header, response_):
    if encryped_header == "1":
        data_to_serialize = convert_decimals_to_float(response_)
        encdata = encrypt_data(json.dumps(data_to_serialize))
        return Response(encdata, status=200)
    return Response(response_, status=200)


def _subject_value(request_data, *keys):
    for key in keys:
        value = request_data.get(key)
        if value is not None:
            if value == "":
                return None
            return value
    return None


def _build_subject_data(request_data, user, include_created=False):
    data = {
        "subject_code": _subject_value(request_data, "subject_code", "subjectcode"),
        "subject_name": _subject_value(request_data, "subject_name", "subjectname"),
        "short_name": _subject_value(request_data, "short_name", "shortname"),
        "course_id": _subject_value(request_data, "course_id"),
        "subject_type": _subject_value(request_data, "subject_type") or "THEORY",
        "theory_credits": _subject_value(request_data, "theory_credits") or 0,
        "practical_credits": _subject_value(request_data, "practical_credits") or 0,
        "total_credits": _subject_value(request_data, "total_credits") or 0,
        "theory_marks": _subject_value(request_data, "theory_marks") or 0,
        "practical_marks": _subject_value(request_data, "practical_marks") or 0,
        "internal_marks": _subject_value(request_data, "internal_marks") or 0,
        "total_marks": _subject_value(request_data, "total_marks") or 0,
        "description": _subject_value(request_data, "description"),
        "status": request_data.get("status", True),
        "og_code": user.og_code,

    }

    if include_created:
        data["createdBy"] = str(user.id)
    else:
        data["updatedBy"] = str(user.id)

    return data


def _build_subject_update_data(request_data, user):
    field_keys = {
        "subject_code": ("subject_code", "subjectcode"),
        "subject_name": ("subject_name", "subjectname"),
        "short_name": ("short_name", "shortname"),
        "course_id": ("course_id",),
        "subject_type": ("subject_type",),
        "theory_credits": ("theory_credits",),
        "practical_credits": ("practical_credits",),
        "total_credits": ("total_credits",),
        "theory_marks": ("theory_marks",),
        "practical_marks": ("practical_marks",),
        "internal_marks": ("internal_marks",),
        "total_marks": ("total_marks",),
        "description": ("description",),
        "status": ("status",),
    }
    data = {}
    for field, keys in field_keys.items():
        if any(key in request_data for key in keys):
            data[field] = _subject_value(request_data, *keys)
    data["updatedBy"] = str(user.id)
    return data


class AddSubject(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encryped_header = ""
        if "encrypted" in request.headers.keys():
            encryped_header = request.headers.get("encrypted")

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        data = _build_subject_data(request_data, request.user, True)

        if data["subject_code"] in (None, ""):
            return _subject_response(encryped_header, {
                "n": 0,
                "msg": "Subject code is required",
                "data": [],
            })

        if data["subject_name"] in (None, ""):
            return _subject_response(encryped_header, {
                "n": 0,
                "msg": "Subject name is required",
                "data": [],
            })

        subject_object = Subject.objects.filter(
            isActive=True,
            subject_code=data["subject_code"]
            ,og_code=str(request.user.og_code)
            
        ).first()
        if subject_object is not None:
            return _subject_response(encryped_header, {
                "n": 0,
                "msg": "Subject Code already exists",
                "data": [],
            })




        subject_object_name = Subject.objects.filter(
            isActive=True,
            subject_name=data["subject_name"]
            ,og_code=str(request.user.og_code)
            
        ).first()
        if subject_object_name is not None:
            return _subject_response(encryped_header, {
                "n": 0,
                "msg": "Subject name already exists",
                "data": [],
            })
        serializer = SubjectSerializer(data=data)
        if serializer.is_valid():
            serializer.save()
            return _subject_response(encryped_header, {
                "n": 1,
                "msg": "Subject added successfully",
                "data": serializer.data,
            })

        return _subject_response(encryped_header, {
            "n": 0,
            "msg": "Subject not added",
            "data": serializer.errors,
        })


class CollegeSubjectFilterList(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    pagination_class = CustomPagination

    def post(self, request):
        encryped_header = ""
        if "encrypted" in request.headers.keys():
            encryped_header = request.headers.get("encrypted")

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        subjectlistobj = Subject.objects.filter(isActive=True,og_code=str(request.user.og_code)).order_by("-createdAt")
        subject_type = request_data.get("subject_type")
        status = request_data.get("status")
        search = request_data.get("search")
        if college := current_college():
            assigned_courses = CollegeCourses.objects.filter(
                college_id=college, og_code=request.user.og_code, isActive=True,
            ).values("course_id")
            mapped_subjects = CourseSubjects.objects.filter(
                course_id__in=assigned_courses, og_code=request.user.og_code, isActive=True,
            ).values("subject_id")
            subjectlistobj = subjectlistobj.filter(pk__in=mapped_subjects)


        if subject_type not in (None, ""):
            subjectlistobj = subjectlistobj.filter(subject_type=subject_type)
        if status not in (None, ""):
            subjectlistobj = subjectlistobj.filter(status=status)
        if search not in (None, ""):
            subjectlistobj = subjectlistobj.filter(
                Q(subject_code__icontains=search)
                | Q(subject_name__icontains=search)
                | Q(short_name__icontains=search)
            )

        if subjectlistobj.exists():
            page4 = self.paginate_queryset(subjectlistobj)
            serializer = SubjectSerializer(page4, many=True)
            for subject in serializer.data:
                cretby = UserAdmin.objects.filter(id=subject["createdBy"]).first()
                if cretby is not None and cretby != "":
                    if cretby.user_type == 5:
                        addedby = str(cretby.first_name) + " " + str(cretby.last_name)
                    else:
                        addedby = cretby.name
                else:
                    addedby = ""
                subject["addedby"] = addedby

            response_ = {
                "n": 1,
                "msg": "Subject list found successfully",
                "data": serializer.data,
            }
            if encryped_header == "1":
                paigna = self.get_paginated_response(serializer.data)
                data_to_serialize = convert_decimals_to_float(paigna)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            return Response(response_, status=200)

        return _subject_response(encryped_header, {
            "n": 0,
            "msg": "subject not found",
            "data": [],
        })


class CollegeSubjectList(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encryped_header = ""
        if "encrypted" in request.headers.keys():
            encryped_header = request.headers.get("encrypted")

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        subjectlistobj = Subject.objects.filter(
            isActive=True,
            status=True,
            og_code=str(request.user.og_code)
        ).order_by("subject_name")

        if request_data.get("catalog") is True and is_portal_admin(request.user):
            subjectlistobj = Subject.objects.filter(isActive=True, og_code=request.user.og_code).order_by("subject_name")

        subject_type = request_data.get("subject_type")

        if subject_type not in (None, ""):
            subjectlistobj = subjectlistobj.filter(subject_type=subject_type)

        serializer = SubjectSerializer(subjectlistobj, many=True)
        return _subject_response(encryped_header, {
            "n": 1,
            "msg": "Subject list found successfully",
            "data": serializer.data,
        })


class UpdateSubject(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encryped_header = ""
        if "encrypted" in request.headers.keys():
            encryped_header = request.headers.get("encrypted")

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        subjectid = request_data.get("subjectid") or request_data.get("subject_id")
        if subjectid in (None, ""):
            return _subject_response(encryped_header, {
                "n": 0,
                "msg": "Subject id not provided",
                "data": [],
            })

        subjectobj = Subject.objects.filter(id=subjectid,isActive=True,og_code=str(request.user.og_code)).first()
        if subjectobj is None:
            return _subject_response(encryped_header, {
                "n": 0,
                "msg": "Subject not found",
                "data": [],
            })

        data = _build_subject_update_data(request_data, request.user)
        subject_code = data.get("subject_code", subjectobj.subject_code)
        if subject_code not in (None, ""):
            subject_object = Subject.objects.filter(
                isActive=True,
                subject_code=subject_code,
                og_code=str(request.user.og_code)
            ).exclude(id=subjectid)
            if subject_object.exists():
                return _subject_response(encryped_header, {
                    "n": 0,
                    "msg": "Subject Code already exists",
                    "data": [],
                })
        subject_object_name = Subject.objects.filter(
            isActive=True,
            subject_name=data["subject_name"]
            ,og_code=str(request.user.og_code)
            
        ).exclude(id=subjectid).first()
        if subject_object_name is not None:
            return _subject_response(encryped_header, {
                "n": 0,
                "msg": "Subject name already exists",
                "data": [],
            })


        
        serializer = SubjectSerializer(subjectobj, data=data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return _subject_response(encryped_header, {
                "n": 1,
                "msg": "Subject updated successfully",
                "data": serializer.data,
            })

        return _subject_response(encryped_header, {
            "n": 0,
            "msg": "Subject not updated",
            "data": serializer.errors,
        })


class DeleteSubject(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encryped_header = ""
        if "encrypted" in request.headers.keys():
            encryped_header = request.headers.get("encrypted")

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        subjectid = request_data.get("subjectid") or request_data.get("subject_id")
        subjectobj = Subject.objects.filter(id=subjectid,isActive=True,og_code=str(request.user.og_code)).first()
        if subjectobj is None:
            return _subject_response(encryped_header, {
                "n": 0,
                "msg": "Subject not found",
                "data": [],
            })

        if blocked := dependency_response(request, subjectobj):
            return blocked

        serializer = SubjectSerializer(
            subjectobj,
            data={"isActive": False, "updatedBy": str(request.user.id)},
            partial=True,
        )
        if serializer.is_valid():
            serializer.save()
            return _subject_response(encryped_header, {
                "n": 1,
                "msg": "Subject deleted successfully",
                "data": serializer.data,
            })

        return _subject_response(encryped_header, {
            "n": 0,
            "msg": "Subject not deleted",
            "data": serializer.errors,
        })


class GetSubjectdetails(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encryped_header = ""
        if "encrypted" in request.headers.keys():
            encryped_header = request.headers.get("encrypted")

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        subjectid = request_data.get("subjectid") or request_data.get("subject_id")
        if subjectid in (None, ""):
            return _subject_response(encryped_header, {
                "n": 0,
                "msg": "Subject id not provided",
                "data": [],
            })

        subjectobj = Subject.objects.filter(id=subjectid,isActive=True,og_code=str(request.user.og_code)).first()
        if subjectobj is None:
            return _subject_response(encryped_header, {
                "n": 0,
                "msg": "Subject not found",
                "data": [],
            })

        serializer = SubjectSerializer(subjectobj)
        return _subject_response(encryped_header, {
            "n": 1,
            "msg": "Subject data found successfully",
            "data": serializer.data,
        })


class DeactivateSubject(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encryped_header = ""
        if "encrypted" in request.headers.keys():
            encryped_header = request.headers.get("encrypted")

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        subjectid = request_data.get("subjectid") or request_data.get("subject_id")
        subjectobj = Subject.objects.filter(id=subjectid,isActive=True,og_code=str(request.user.og_code)).first()
        if subjectobj is None:
            return _subject_response(encryped_header, {
                "n": 0,
                "msg": "Subject not found",
                "data": [],
            })

        if subjectobj.status is False:
            return _subject_response(encryped_header, {
                "n": 0,
                "msg": "Subject already deactivated",
                "data": [],
            })

        subjectobj.status = False
        subjectobj.updatedBy = str(request.user.id)
        subjectobj.save()
        return _subject_response(encryped_header, {
            "n": 1,
            "msg": "Subject deactivated successfully",
            "data": "",
        })


class ActivateSubject(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encryped_header = ""
        if "encrypted" in request.headers.keys():
            encryped_header = request.headers.get("encrypted")

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        subjectid = request_data.get("subjectid") or request_data.get("subject_id")
        subjectobj = Subject.objects.filter(id=subjectid,isActive=True,og_code=str(request.user.og_code)).first()
        if subjectobj is None:
            return _subject_response(encryped_header, {
                "n": 0,
                "msg": "Subject not found",
                "data": [],
            })

        if subjectobj.status is True:
            return _subject_response(encryped_header, {
                "n": 0,
                "msg": "Subject is already active",
                "data": [],
            })

        subjectobj.status = True
        subjectobj.updatedBy = str(request.user.id)
        subjectobj.save()
        return _subject_response(encryped_header, {
            "n": 1,
            "msg": "Subject activated successfully",
            "data": "",
        })


class AddStudyMaterial(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def post(self,request):
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')


        academic_year_id = request.POST.get('academic_year_id')
        course_id = request.POST.get('course_id')
        class_id = request.POST.get('class_id')
        semester_id = request.POST.get('semester_id')
        subject_id = request.POST.get('subject_id')
        lesson_plan_id = request.POST.get('lesson_plan_id')
        lesson_plan_unit_id = request.POST.get('lesson_plan_unit_id')
        material_type = request.POST.get('material_type')
        
        
        filetype = request.POST.get('filetype')
        filematerialname =request.POST.get('filematerialname')
        fileInput = request.FILES.get('fileInput')
        linkInput = request.POST.get('linkInput')
        userid = str(request.user.id)
        if course_id is not None and course_id != '':
            mobj = StudyMaterial.objects.filter(material_label=filematerialname,course_id=course_id,academic_year_id=academic_year_id,class_id=class_id,semester_id=semester_id,subject_id=subject_id,lesson_plan_unit_id=lesson_plan_unit_id,material_type=material_type,og_code=str(request.user.og_code)).first()
            if mobj is None:
                course_folder_name = sanitize_filename(coursename)
                folder_path = os.path.join(settings.MEDIA_ROOT,'media','Study Material',course_folder_name)
                if moduleid not in [None, '', 'null']:
                    try:
                        module_id = moduleid
                    except ValueError:
                        module_id = None
                else:
                    module_id = None

                if filetype != 'link':
                    file_url=save_file(folder_path,fileInput,request)
                else:
                    file_url = ''
                StudyMaterial.objects.create(course_id=course_id,module_id=module_id,material_type=filetype,material_link=linkInput,material_file=file_url,language=language,material_label=filematerialname,createdBy = userid,og_code=str(request.user.og_code))

                response_={
                        "n": 1,
                        "msg": 'Course material added  successfully',
                        "data":''
                    }
                if encryped_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
            else:
                response_={
                        "n": 0,
                        "msg": 'Study Material already exist!',
                        "data":[]
                    }
                if encryped_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)

        else:
            response_={
                        "n": 0,
                        "msg": 'Course id not provided',
                        "data":[]
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)



class LectureStudyMaterialContext(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def response(self, request, n, message, data=None):
        payload = {"n": n, "msg": message, "data": data}
        if request.headers.get("encrypted") == "1":
            return Response(encrypt_data(json.dumps(payload)))
        return Response(payload)

    def owned_lecture(self, request, lecture_id):
        lectures = LectureEntry.objects.filter(pk=lecture_id, og_code=str(request.user.og_code), isActive=True)
        if not is_portal_admin(request.user):
            lectures = lectures.filter(faculty_id=str(request.user.id))
        return lectures.first()

    def execution_units(self, lecture):
        executions = LessonPlanExecution.objects.filter(
            lecture_entry_id=lecture.id, og_code=lecture.og_code, isActive=True,
        )
        return LessonPlanUnit.objects.filter(
            pk__in=executions.values("lesson_plan_unit_id"), og_code=lecture.og_code, isActive=True,
        ).order_by("lesson_plan_id", "unit_number", "sequence_number", "id")

    def post(self, request):
        request_data, error = handle_request_body(request)
        if error:
            return error
        try:
            lecture_id = serializers.IntegerField(min_value=1).run_validation(request_data.get("lecture_entry_id"))
        except serializers.ValidationError:
            return self.response(request, 0, "Select a saved lecture first")
        lecture = self.owned_lecture(request, lecture_id)
        if lecture is None:
            return self.response(request, 0, "Lecture entry not found")

        units = list(self.execution_units(lecture).values(
            "id", "lesson_plan_id", "unit_number", "unit_title", "topics",
        ))
        plans = {
            plan['id']: plan for plan in LessonPlan.objects.filter(
            pk__in={unit["lesson_plan_id"] for unit in units}, og_code=lecture.og_code, isActive=True,
            ).values('id', 'title', 'subject_id')
        }
        units = [unit for unit in units if unit['lesson_plan_id'] in plans]
        for unit in units:
            unit['plan_title'] = plans[unit['lesson_plan_id']]['title']
        return self.response(request, 1, "Lecture lesson plans found", {
            'scope': {
                'date': lecture.lecture_date.isoformat(),
                'academic_year_id': lecture.academic_year_id,
                'course_id': lecture.course_id,
                'class_id': lecture.class_id,
                'semester_id': lecture.semester_id,
                'subject_id': plans[units[0]['lesson_plan_id']]['subject_id'] if units else None,
                'timetable_slot_id': lecture.timetable_slot_id,
            },
            'units': units,
        })


class StudyMaterialUploadInput(serializers.Serializer):
    lecture_entry_id = serializers.IntegerField(min_value=1)
    lesson_plan_unit_id = serializers.IntegerField(min_value=1)
    title = serializers.CharField(max_length=255)
    description = serializers.CharField(required=False, allow_blank=True, default="")
    is_published = serializers.BooleanField(required=False, default=False)
    material_type = serializers.ChoiceField(choices=["FILE", "TEXT", "LINK"])
    material_text = serializers.CharField(required=False, allow_blank=True, default="")
    material_link = serializers.URLField(required=False, allow_blank=True, max_length=2048, default="")
    documents = serializers.ListField(child=serializers.FileField(), required=False, default=list)

    def validate(self, values):
        material_type = values["material_type"]
        if material_type == "TEXT" and not values["material_text"]:
            raise serializers.ValidationError("Enter the study notes")
        if material_type == "LINK" and not values["material_link"].lower().startswith(("http://", "https://")):
            raise serializers.ValidationError("Enter an HTTP or HTTPS study material link")
        if material_type == "FILE":
            documents = values["documents"]
            if not documents:
                raise serializers.ValidationError("Choose at least one file")
            allowed = {"pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx", "txt", "csv",
                       "jpg", "jpeg", "png", "webp", "mp4", "webm", "mp3", "wav", "zip", "rar"}
            if any(document.name.rpartition(".")[2].lower() not in allowed for document in documents):
                raise serializers.ValidationError("One or more file types are unsupported")
        return values


class UploadStudyMaterial(LectureStudyMaterialContext):
    def post(self, request):
        input_serializer = StudyMaterialUploadInput(data={
            **{field: request.data[field] for field in StudyMaterialUploadInput().fields if field in request.data},
            "documents": request.FILES.getlist("documents"),
        })
        if not input_serializer.is_valid():
            field, errors = next(iter(input_serializer.errors.items()))
            return self.response(request, 0, f"{field}: {errors[0]}")

        values = input_serializer.validated_data
        lecture = self.owned_lecture(request, values["lecture_entry_id"])
        if lecture is None:
            return self.response(request, 0, "Lecture entry not found")

        unit = self.execution_units(lecture).filter(pk=values["lesson_plan_unit_id"]).first()
        plan = LessonPlan.objects.filter(
            pk=unit.lesson_plan_id if unit else None, og_code=lecture.og_code, isActive=True,
            academic_year_id=lecture.academic_year_id, class_id=lecture.class_id,
            course_id=lecture.course_id, semester_id=lecture.semester_id,
        ).first()
        if plan is None:
            return self.response(request, 0, "Select a lesson plan unit from this lecture")

        actor = str(request.user.id)
        stored_files = []
        try:
            with transaction.atomic():
                material = StudyMaterial.objects.create(
                    og_code=lecture.og_code, faculty_id=lecture.faculty_id, createdBy=actor,
                    academic_year_id=lecture.academic_year_id, class_id=lecture.class_id,
                    course_id=lecture.course_id, semester_id=lecture.semester_id, subject_id=plan.subject_id,
                    lecture_entry_id=lecture.id, lesson_plan_id=plan.id, lesson_plan_unit_id=unit.id,
                    title=values["title"], description=values["description"],
                    is_published=values["is_published"], published_at=timezone.now() if values["is_published"] else None,
                )
                kind = values["material_type"]
                if kind == "FILE":
                    for index, document in enumerate(values["documents"]):
                        item = StudyMaterialItem(
                            study_material_id=material.id, uploaded_by=actor,
                            createdBy=actor, material_label=document.name,
                            material_type=kind, original_file_name=document.name,
                            mime_type=(document.content_type or "")[:150], file_size_bytes=document.size,
                            display_order=index,
                        )
                        item.material_file.save(document.name, document, save=False)
                        stored_files.append((item.material_file.storage, item.material_file.name))
                        item.save()
                else:
                    StudyMaterialItem.objects.create(
                        study_material_id=material.id, uploaded_by=actor,
                        createdBy=actor, material_label=values["title"], material_type=kind,
                        material_text=values["material_text"] if kind == "TEXT" else "",
                        material_link=values["material_link"] if kind == "LINK" else "",
                    )
        except Exception:
            for storage, name in stored_files:
                storage.delete(name)
            raise
        return self.response(request, 1, "Study material uploaded successfully", {"id": material.id})


class GetCourseClases(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encryped_header = ""
        if "encrypted" in request.headers.keys():
            encryped_header = request.headers.get("encrypted")

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        course_id = request_data.get("course_id")
        if course_id is None or course_id =='':
            response_={
                            "n": 0,
                            "msg": 'Course id not found',
                            "data":[]
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)


        courseobj = Course.objects.filter(id=course_id,isActive=True,og_code=str(request.user.og_code)).first()
        if courseobj is None:
            response_={
                            "n": 0,
                            "msg": 'Course not found',
                            "data":[]
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)


        class_ids=list(CourseClass.objects.filter(course_id=course_id,isActive=True,og_code=str(request.user.og_code)).values_list('class_id',flat=True))
        class_objs=ClassGroup.objects.filter(id__in=class_ids,isActive=True,og_code=str(request.user.og_code))
        serializer=ClassGroupSerializer(class_objs,many=True)

        response_={
                        "n": 1,
                        "msg": 'Course classes founds',
                        "data":serializer.data
                    }
        if encryped_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)

class GetClassSemesters(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encryped_header = ""
        if "encrypted" in request.headers.keys():
            encryped_header = request.headers.get("encrypted")

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        class_id = request_data.get("class_id")
        if class_id is None or class_id =='':
            response_={
                            "n": 0,
                            "msg": 'class id not found',
                            "data":[]
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)


        classobj = ClassGroup.objects.filter(id=class_id,isActive=True,og_code=str(request.user.og_code)).first()
        if classobj is None:
            response_={
                            "n": 0,
                            "msg": 'class not found',
                            "data":[]
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)

        from master.campus_masters import available_master_queryset

        semester_objs = available_master_queryset(
            Semester.objects.filter(id__in=classobj.semester_ids, isActive=True),
            request.user.og_code, "semester",
        )
        serializer=SemesterSerializer(semester_objs,many=True)

        response_={
                    "n": 1,
                    "msg": 'Class Semesters founds',
                    "data":serializer.data
                    }
        if encryped_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)

class GetCourseSemesters(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encryped_header = ""
        if "encrypted" in request.headers.keys():
            encryped_header = request.headers.get("encrypted")

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        course_id = request_data.get("course_id")
        if course_id is None or course_id =='':
            response_={
                            "n": 0,
                            "msg": 'course id not found',
                            "data":[]
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)


        courseobj = Course.objects.filter(id=course_id,isActive=True,og_code=str(request.user.og_code)).first()
        if courseobj is None:
            response_={
                            "n": 0,
                            "msg": 'course not found',
                            "data":[]
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)

        print("str(courseobj.semester_count)",str(courseobj.semester_count))

        if courseobj.semester_count is None:
            response_={
                            "n": 0,
                            "msg": 'course semester count not found',
                            "data":[]
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)


        semester_objs=Semester.objects.filter(semester_number__lte=str(courseobj.semester_count),isActive=True,)
        print("semester_objs",semester_objs)
        serializer=SemesterSerializer(semester_objs,many=True)

        response_={
                    "n": 1,
                    "msg": 'Course Semesters founds',
                    "data":serializer.data
                    }
        if encryped_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)

class SubjectListByCourseAndSemester(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encryped_header = ""
        if "encrypted" in request.headers.keys():
            encryped_header = request.headers.get("encrypted")

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        course_id = request_data.get("course_id")
        if course_id is None or course_id =='':
            response_={
                            "n": 0,
                            "msg": 'course id not found',
                            "data":[]
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
            
        semester_id = request_data.get("semester_id")
        if semester_id is None or semester_id =='':
            response_={
                            "n": 0,
                            "msg": 'semester id not found',
                            "data":[]
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)

        courseobj = Course.objects.filter(id=course_id,isActive=True,og_code=str(request.user.og_code)).first()
        if courseobj is None:
            response_={
                            "n": 0,
                            "msg": 'course not found',
                            "data":[]
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)

        semester_objs=Semester.objects.filter(id=semester_id,isActive=True,).first()
        if semester_objs is None:
            response_={
                            "n": 0,
                            "msg": 'Semester not found',
                            "data":[]
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)



        mappings = CourseSubjects.objects.filter(
            course_id=course_id, semester_no=semester_id, isActive=True, og_code=request.user.og_code,
        )
        if class_id := request_data.get("class_id"):
            try:
                class_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1).run_validation(class_id)
            except serializers.ValidationError:
                return Response({"n": 0, "msg": "Select a valid class", "data": []})
            mappings = mappings.filter(Q(class_id=class_id) | Q(class_id__isnull=True))
        subject_ids = mappings.values_list("subject_id", flat=True)
        subjects_objs=Subject.objects.filter(id__in=subject_ids,isActive=True)
        serializer=SubjectSerializer(subjects_objs,many=True)

        response_={
                    "n": 1,
                    "msg": 'Class Semesters founds',
                    "data":serializer.data
                    }
        if encryped_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)

class GetFacultySubjectsByAcademicYearCourseClassSemester(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encryped_header = ""
        if "encrypted" in request.headers.keys():
            encryped_header = request.headers.get("encrypted")

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        academic_year_id = request_data.get("academic_year_id")
        if academic_year_id is None or academic_year_id =='':
            response_={
                            "n": 0,
                            "msg": 'academic year id not found',
                            "data":[]
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
            
        course_id = request_data.get("course_id")
        if course_id is None or course_id =='':
            response_={
                            "n": 0,
                            "msg": 'course id not found',
                            "data":[]
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        class_id = request_data.get("class_id")
        if class_id is None or class_id =='':
            response_={
                            "n": 0,
                            "msg": 'class id not found',
                            "data":[]
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        semester_id = request_data.get("semester_id")
        if semester_id is None or semester_id =='':
            response_={
                            "n": 0,
                            "msg": 'semester id not found',
                            "data":[]
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)






        course_subject_ids = CourseSubjects.objects.filter(
            Q(class_id=class_id) | Q(class_id__isnull=True),
            course_id=course_id, semester_no=semester_id, isActive=True, og_code=request.user.og_code,
        ).values_list("subject_id", flat=True)
        print("course_subject_ids",course_subject_ids)

        faculty_id = str(request.user.id)
        if selected_faculty := request_data.get("faculty_id"):
            if is_portal_admin(request.user):
                faculty_id = str(selected_faculty)
            elif has_department_menu(request.user, "/admin/lesson-plans"):
                try:
                    staff_id = UUID(str(selected_faculty))
                except (TypeError, ValueError):
                    return Response({"n": 0, "msg": "Select a valid faculty member."}, status=400)
                if not (department_courses(request.user).filter(pk=course_id).exists()
                        and department_staff(request.user).filter(pk=staff_id).exists()):
                    return Response({"n": 0, "msg": "Select faculty and courses from your department."}, status=403)
                faculty_id = str(staff_id)
        faculty_subject_ids=list(FacultyCourseAllocation.objects.filter(
            Q(semester_id=semester_id) | Q(semester_id__isnull=True),
            Q(class_id=class_id) | Q(class_id__isnull=True),
            faculty_id=faculty_id, course_id=course_id, academic_year_id=academic_year_id,
            isActive=True, subject_id__in=course_subject_ids, og_code=str(request.user.og_code),
        ).values_list('subject_id', flat=True))
        print("faculty_subject_ids",faculty_subject_ids)

        if selected_date := request_data.get("date"):
            try:
                selected_date = date.fromisoformat(selected_date)
            except (ValueError, TypeError):
                selected_date = None
            if selected_date:
                templates = TimetableTemplate.objects.filter(
                    academic_year_id=academic_year_id, course_id=course_id, class_group_id=class_id,
                    semester_id=semester_id, og_code=request.user.og_code, isActive=True,
                )
                staff_covers = covers_for_day(request.user.og_code, selected_date).filter(adjacent_faculty_id=faculty_id)
                covered = TimetableSlot.objects.filter(
                    pk__in=staff_covers.values("slot_id"), timetable_template_id__in=templates.values("id"),
                    og_code=request.user.og_code, isActive=True,
                ).values_list("subject_id", flat=True)
                faculty_subject_ids += [int(subject) for subject in covered if str(subject).isdigit()]
        subjects_objs=Subject.objects.filter(id__in=faculty_subject_ids,isActive=True,og_code=request.user.og_code)
        serializer=SubjectSerializer(subjects_objs,many=True)

        response_={
                    "n": 1,
                    "msg": 'Subjects founds Successfully',
                    "data":serializer.data
                    }
        if encryped_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)

class AllocateSubjectToStudent(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        request_data, error = handle_request_body(request)
        if error:
            return error

        def respond(n, msg, data=None):
            response = {"n": n, "msg": msg, "data": [] if data is None else data}
            if request.headers.get("encrypted") == "1":
                return Response(encrypt_data(json.dumps(convert_decimals_to_float(response))))
            return Response(response)

        def input_list(key, validator):
            values = request_data.get(key)
            return serializers.ListField(child=validator, allow_empty=False).run_validation(
                values if isinstance(values, list) else [values],
            )

        integer = serializers.IntegerField(min_value=1, max_value=2**63 - 1)
        try:
            scope = {key: integer.run_validation(request_data.get(key)) for key in
                     ("course_id", "class_id", "academic_year_id", "semester_id")}
            subject_ids = set(input_list("subject_ids", integer))
            student_ids = set(input_list("student_ids", serializers.UUIDField()))
        except serializers.ValidationError:
            return respond(0, "Select an academic year, course, class, semester, students, and subjects")

        org = str(request.user.og_code)
        scope["og_code"] = org
        with transaction.atomic():
            subjects = CourseSubjects.objects.filter(
                Q(class_id=scope["class_id"]) | Q(class_id__isnull=True),
                course_id=scope["course_id"], semester_no=scope["semester_id"], og_code=org, isActive=True,
            )
            valid_subject_ids = set(Subject.objects.filter(
                id__in=subjects.values("subject_id"), og_code=org, isActive=True,
            ).values_list("id", flat=True))
            if not subject_ids.issubset(valid_subject_ids):
                return respond(0, "One or more subjects are outside this class and semester")

            students = list(Candidate.objects.select_for_update().filter(id__in=student_ids, og_code=org, isActive=True)
                            .order_by("id"))
            classes = academic_roster_classes(org, scope["academic_year_id"], scope["course_id"], student_ids)
            if len(students) != len(student_ids) or any(
                str(student.id) not in classes
                or (classes[str(student.id)] or student.class_group_id) != str(scope["class_id"])
                for student in students
            ):
                return respond(0, "One or more students are outside this class roster")

            existing = StudentSubjectAllocation.objects.filter(
                **scope, student_id__in=classes, subject_id__in=subject_ids,
            ).order_by("id")
            existing_by_key = {}
            for allocation in existing:
                existing_by_key.setdefault((allocation.student_id, allocation.subject_id), allocation)

            to_add = []
            to_enable = []
            for student in students:
                student_id = str(student.id)
                for subject_id in subject_ids:
                    stored = existing_by_key.get((student_id, subject_id))
                    if stored is None:
                        to_add.append(StudentSubjectAllocation(**scope, student_id=student_id, subject_id=subject_id))
                    elif not stored.isActive:
                        to_enable.append(stored.id)
            StudentSubjectAllocation.objects.bulk_create(to_add)
            existing.filter(id__in=to_enable).update(isActive=True)
        return respond(1, "Subjects allocated successfully", [{"id": str(student.id)} for student in students])


class RemoveStudentSubjectInputSerializer(serializers.Serializer):
    student_id = serializers.UUIDField()
    subject_id = serializers.IntegerField(min_value=1)
    course_id = serializers.IntegerField(min_value=1)
    class_id = serializers.IntegerField(min_value=1)
    academic_year_id = serializers.IntegerField(min_value=1)
    semester_id = serializers.IntegerField(min_value=1)


class RemoveSubjectFromStudent(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        input_serializer = RemoveStudentSubjectInputSerializer(data=request_data)
        if not input_serializer.is_valid():
            field, messages = next(iter(input_serializer.errors.items()))
            return self._respond(request, 0, f'{field}: {messages[0]}')

        scope = input_serializer.validated_data.copy()
        scope['student_id'] = str(scope['student_id'])
        scope['og_code'] = str(request.user.og_code)
        if not Course.objects.filter(pk=scope["course_id"], og_code=scope["og_code"], isActive=True).exists():
            return self._respond(request, 0, "Course is unavailable")
        with transaction.atomic():
            # Use the same student lock as the allocation save.
            student = Candidate.objects.select_for_update().filter(
                id=scope['student_id'], og_code=scope['og_code'], isActive=True,
            ).first()
            if student is None:
                return self._respond(request, 0, 'Student not found')

            removed = StudentSubjectAllocation.objects.filter(**scope, isActive=True).update(isActive=False)

        message = 'Subject removed from student' if removed else 'Subject was already unassigned'
        return self._respond(request, 1, message)

    def _respond(self, request, status, message):
        response = {'n': status, 'msg': message, 'data': []}
        if request.headers.get('encrypted') == '1':
            return Response(encrypt_data(json.dumps(response)))
        return Response(response)


class BulkUploadLessonPlan(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    required_headers = [
        "Lesson Plan Title",
        "Unit No",
        "Unit Title",
        "Topics",
        "Planned Lectures",
        "Planned Start Date",
        "Planned End Date",
        "Teaching Method",
        "Reference",
        "CO Mapping",
        "Remarks",
    ]

    def post(self, request):
        encryped_header = ""
        if "encrypted" in request.headers.keys():
            encryped_header = request.headers.get("encrypted")

        academic_year_id = request.data.get("academic_year_id")
        course_id = request.data.get("course_id")
        class_id = request.data.get("class_id")
        semester_id = request.data.get("semester_id")
        subject_id = request.data.get("subject_id")
        excel_file = request.FILES.get("excel_file")
        org = str(request.user.og_code)
        prepared_by = str(request.user.id)
        if faculty_id := request.data.get("faculty_id"):
            admin = is_portal_admin(request.user)
            if not admin and not has_department_menu(request.user, "/admin/lesson-plans"):
                return Response({"n": 0, "msg": "Lesson Plan Management access required."}, status=403)
            try:
                faculty_id = UUID(faculty_id)
            except (TypeError, ValueError):
                return self._respond(encryped_header, {"n": 0, "msg": "Select a valid faculty member.", "data": []})
            staff = UserAdmin.objects.filter(og_code=org, role=5, isActive=True, deactivate=False)
            if not admin:
                try:
                    valid_course = department_courses(request.user).filter(pk=int(course_id or 0)).exists()
                except (TypeError, ValueError, OverflowError):
                    valid_course = False
                if not valid_course:
                    return Response({"n": 0, "msg": "Select a course from your department."}, status=403)
                staff = department_staff(request.user)
            faculty = staff.filter(pk=faculty_id).first()
            if faculty is None:
                return self._respond(encryped_header, {"n": 0, "msg": "Faculty member not found.", "data": []})
            prepared_by = str(faculty.id)

        required_fields = {
            "academic_year_id": academic_year_id,
            "course_id": course_id,
            "class_id": class_id,
            "semester_id": semester_id,
            "subject_id": subject_id,
        }
        for field_name, field_value in required_fields.items():
            if field_value is None or field_value == "":
                return self._respond(encryped_header, {
                    "n": 0,
                    "msg": field_name.replace("_", " ") + " not found",
                    "data": [],
                })

        if excel_file is None:
            return self._respond(encryped_header, {
                "n": 0,
                "msg": "Please upload lesson plan excel file",
                "data": [],
            })

        if not excel_file.name.endswith("xlsx"):
            return self._respond(encryped_header, {
                "n": 0,
                "msg": "File format not supported",
                "data": [],
            })

        dataset = Dataset()
        try:
            imported_data = dataset.load(excel_file.read(), format="xlsx")
        except UnsupportedFormat:
            return self._respond(encryped_header, {
                "n": 0,
                "msg": "XLSX support is not installed. Please install openpyxl in the project venv using: pip install openpyxl",
                "data": [],
            })
        missing_headers = [
            header for header in self.required_headers
            if header not in imported_data.headers
        ]

        if missing_headers:
            return self._respond(encryped_header, {
                "n": 0,
                "msg": "Invalid lesson plan template",
                "data": missing_headers,
                "headers": self.required_headers,
            })

        row_errors = []
        lesson_plan_rows = {}

        for row_number, row in enumerate(imported_data.dict, start=2):
            if self._is_blank_row(row):
                continue

            title = self._clean(row.get("Lesson Plan Title"))
            unit_number = self._positive_int(row.get("Unit No"))
            unit_title = self._clean(row.get("Unit Title"))
            topics = self._clean(row.get("Topics"))
            planned_lectures = self._positive_int(row.get("Planned Lectures"))
            planned_start_date = self._parse_date(row.get("Planned Start Date"))
            planned_end_date = self._parse_date(row.get("Planned End Date"))

            errors = []
            if title == "":
                errors.append("Lesson Plan Title is required")
            if unit_number is None:
                errors.append("Unit No must be a positive number")
            if unit_title == "":
                errors.append("Unit Title is required")
            if topics == "":
                errors.append("Topics is required")
            if planned_lectures is None:
                errors.append("Planned Lectures must be a positive number")
            if planned_start_date == "invalid":
                errors.append("Planned Start Date must be yyyy-mm-dd")
            if planned_end_date == "invalid":
                errors.append("Planned End Date must be yyyy-mm-dd")
            if planned_start_date not in (None, "invalid") and planned_end_date not in (None, "invalid") and planned_start_date > planned_end_date:
                errors.append("Planned Start Date cannot be after Planned End Date")

            if errors:
                row_errors.append({
                    "row": row_number,
                    "errors": errors,
                    "data": self._serialize_row(row),
                })
                continue

            lesson_plan_rows.setdefault(title, []).append({
                "unit_number": unit_number,
                "unit_title": unit_title,
                "topics": topics,
                "planned_lectures": planned_lectures,

                "planned_start_date": planned_start_date,
                "planned_end_date": planned_end_date,
                "reference": self._clean(row.get("Reference")),

                "teaching_method": self._clean(row.get("Teaching Method")),
                "co_mapping": self._clean(row.get("CO Mapping")),
                "remarks": self._clean(row.get("Remarks")),
            })

        if row_errors:
            return self._respond(encryped_header, {
                "n": 0,
                "msg": "Lesson plan not uploaded",
                "data": row_errors,
                "headers": self.required_headers,
            })

        if not lesson_plan_rows:
            return self._respond(encryped_header, {
                "n": 0,
                "msg": "No lesson plan rows found",
                "data": [],
                "headers": self.required_headers,
            })

        created_count = 0
        updated_count = 0
        unit_count = 0
        uploaded_plans = []

        with transaction.atomic():
            scope = dict(
                academic_year_id=academic_year_id, course_id=course_id, class_id=class_id,
                semester_id=semester_id, subject_id=subject_id, prepared_by=prepared_by, og_code=org,
            )
            existing = LessonPlan.objects.filter(**scope, title__in=lesson_plan_rows, isActive=True)
            existing_ids = list(existing.select_for_update().values_list("pk", flat=True))
            if LessonPlanExecution.objects.filter(lesson_plan_id__in=existing_ids, isActive=True, og_code=org).exists():
                return self._respond(encryped_header, {
                    "n": 0, "msg": "A plan in this workbook already has lectures recorded. Use a new plan title to upload another plan.", "data": [],
                })
            for title, unit_rows in lesson_plan_rows.items():
                total_planned_lectures = sum(
                    unit["planned_lectures"] for unit in unit_rows
                )

                lesson_plan, created = LessonPlan.objects.update_or_create(
                    **scope,
                    title=title,
                    isActive=True,
                    defaults={
                        "total_planned_lectures": total_planned_lectures,
                        "status": "PENDING",
                        "createdBy": str(request.user.id),
                        "isActive": True,
                    },
                )

                if created:
                    created_count += 1
                else:
                    updated_count += 1

                LessonPlanUnit.objects.filter(
                    lesson_plan_id=lesson_plan.id,
                    isActive=True,og_code=str(request.user.og_code),
                ).update(isActive=False, updatedBy=str(request.user.id))

                for sequence_number, unit in enumerate(unit_rows, start=1):
                    LessonPlanUnit.objects.create(
                        lesson_plan_id=lesson_plan.id,
                        unit_number=unit["unit_number"],
                        unit_title=unit["unit_title"],
                        topics=unit["topics"],
                        planned_lectures=unit["planned_lectures"],
                        planned_start_date=unit["planned_start_date"],
                        planned_end_date=unit["planned_end_date"],
                        reference=unit["reference"],
                        teaching_method=unit["teaching_method"],
                        co_mapping=unit["co_mapping"],
                        remarks=unit["remarks"],
                        sequence_number=sequence_number,
                        createdBy=str(request.user.id),
                        og_code=str(request.user.og_code),
                    )
                    unit_count += 1

                uploaded_plans.append({
                    "lesson_plan_id": lesson_plan.id,
                    "title": title,
                    "total_planned_lectures": total_planned_lectures,
                    "unit_count": len(unit_rows),
                })

        return self._respond(encryped_header, {
            "n": 1,
            "msg": "Lesson plan uploaded successfully",
            "data": {
                "created_count": created_count,
                "updated_count": updated_count,
                "unit_count": unit_count,
                "lesson_plans": uploaded_plans,
            },
        })

    def _respond(self, encryped_header, response_):
        if encryped_header == "1":
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata, status=200)
        return Response(response_, status=200)

    def _clean(self, value):
        if value is None:
            return ""
        return str(value).strip()

    def _is_blank_row(self, row):
        return all(self._clean(row.get(header)) == "" for header in self.required_headers)

    def _serialize_row(self, row):
        return {
            header: self._clean(row.get(header))
            for header in self.required_headers
        }

    def _positive_int(self, value):
        if value is None or value == "":
            return None
        try:
            number = int(float(value))
        except (TypeError, ValueError):
            return None
        if number <= 0:
            return None
        return number

    def _parse_date(self, value):
        if value is None or value == "":
            return None
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value

        value = str(value).strip()
        for date_format in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
            try:
                return datetime.strptime(value, date_format).date()
            except ValueError:
                pass
        return "invalid"


class BulkUploadLessonPlanLectures(BulkUploadLessonPlan):
    required_headers = (
        "Unit", "Details", "LectureNo", "Reference", "TeachingMethod",
        "ScheduleDate", "COMapping", "Remarks",
    )

    def post(self, request):
        encrypted = request.headers.get("encrypted")

        def respond(n, msg, data=None):
            return self._respond(encrypted, {"n": n, "msg": msg, "data": data})

        scope = {}
        for field in ("academic_year_id", "course_id", "class_id", "semester_id", "subject_id"):
            value = request.data.get(field)
            if not str(value).isascii() or not str(value).isdecimal() or not 0 < int(value) < 2**63:
                return respond(0, f"{field} must be a positive ID")
            scope[field] = int(value)
        title = self._clean(request.data.get("title"))
        if len(title) > 255:
            return respond(0, "title must be at most 255 characters")

        upload = request.FILES.get("excel_file")
        if not upload or not upload.name.lower().endswith(".xlsx"):
            return respond(0, "Upload an .xlsx file in excel_file")
        try:
            sheet = Dataset().load(upload.read(), format="xlsx")
        except UnsupportedFormat:
            return respond(0, "XLSX support requires openpyxl in the server environment")
        except Exception:
            return respond(0, "Unable to read the Excel workbook")

        missing = [header for header in self.required_headers if header not in (sheet.headers or [])]
        if missing:
            return respond(0, "Missing Excel columns", missing)

        romans = dict(zip(
            "I II III IV V VI VII VIII IX X XI XII XIII XIV XV XVI XVII XVIII XIX XX".split(),
            range(1, 21),
        ))
        units, chapters, seen, errors = [], set(), set(), []
        for row_number, row in enumerate(sheet.dict, start=2):
            if self._is_blank_row(row):
                continue
            unit = self._clean(row["Unit"]).upper()
            number = self._clean(row["LectureNo"])
            unit_number = romans.get(unit) or self._lecture_upload_number(unit)
            lecture_number = self._lecture_upload_number(number)
            details = self._clean(row["Details"])
            scheduled_date = self._parse_date(row["ScheduleDate"])
            if not unit_number or not lecture_number or not details or scheduled_date in (None, "invalid"):
                errors.append({"row": row_number, "message": "Provide Unit (1 or I), Details, a positive whole LectureNo, and a valid ScheduleDate"})
                continue
            if lecture_number in seen:
                errors.append({"row": row_number, "message": f"Duplicate LectureNo {lecture_number}"})
                continue
            seen.add(lecture_number)
            optional = {
                field: self._clean(row[header])
                for header, field in (
                    ("Reference", "reference"), ("TeachingMethod", "teaching_method"),
                    ("COMapping", "co_mapping"), ("Remarks", "remarks"),
                )
            }
            if len(optional["co_mapping"]) > 255:
                errors.append({"row": row_number, "message": "COMapping must be at most 255 characters"})
                continue
            chapters.add(unit_number)
            units.append(LessonPlanUnit(
                unit_number=unit_number,
                unit_title=f"Unit {unit_number} - Lecture {lecture_number}",
                topics=details, sequence_number=lecture_number, planned_lectures=1,
                planned_start_date=scheduled_date, planned_end_date=scheduled_date,
                **optional,
            ))
        if errors or not units:
            return respond(0, "Upload contains invalid rows" if errors else "No lectures found", errors)

        org = str(request.user.og_code or "")
        actor = str(request.user.id)
        faculty_id = str(request.data.get("faculty_id") or actor)
        if faculty_id != actor and not is_portal_admin(request.user):
            return respond(0, "Only an administrator can upload on behalf of another faculty member")
        with transaction.atomic():
            course = Course.objects.select_for_update().filter(
                pk=scope["course_id"], og_code=org, isActive=True,
            ).first()
            if course is None:
                return respond(0, "Course not found")
            subject = Subject.objects.filter(
                pk=scope["subject_id"], og_code=org, isActive=True,
            ).only("subject_name").first()
            if not (
                AcademicYear.objects.filter(pk=scope["academic_year_id"], og_code=org, isActive=True).exists()
                and ClassGroup.objects.filter(pk=scope["class_id"], og_code=org, isActive=True).exists()
                and Semester.objects.filter(pk=scope["semester_id"], isActive=True).exists()
                and subject is not None
            ):
                return respond(0, "Invalid academic year, class, semester or subject")
            if not FacultyCourseAllocation.objects.filter(
                Q(semester_id=scope["semester_id"]) | Q(semester_id__isnull=True),
                Q(class_id=scope["class_id"]) | Q(class_id__isnull=True),
                faculty_id=faculty_id, course_id=scope["course_id"], academic_year_id=scope["academic_year_id"],
                subject_id=scope["subject_id"], og_code=org, isActive=True,
            ).exists() or not CourseSubjects.objects.filter(
                Q(class_id=scope["class_id"]) | Q(class_id__isnull=True),
                course_id=scope["course_id"], semester_no=scope["semester_id"], subject_id=scope["subject_id"], og_code=org, isActive=True,
            ).exists():
                return respond(0, "This subject is not assigned to the selected faculty for this academic scope")
            title = title or subject.subject_name
            plan, created = LessonPlan.objects.update_or_create(
                **scope, title=title, og_code=org, prepared_by=faculty_id,
                defaults={
                    "createdBy": actor, "isActive": True,
                    "total_planned_lectures": len(units), "status": "PENDING",
                },
            )
            LessonPlanUnit.objects.filter(
                lesson_plan_id=plan.pk, og_code=org, isActive=True,
            ).update(isActive=False, updatedBy=actor)
            for unit in units:
                unit.lesson_plan_id = plan.pk
                unit.og_code = org
                unit.createdBy = actor
            LessonPlanUnit.objects.bulk_create(units)
        return respond(1, "Lesson plan uploaded successfully", {
            "lesson_plan_id": plan.pk, "unit_count": len(chapters),
            "lecture_count": len(units), "created": created,
        })

    @staticmethod
    def _lecture_upload_number(value):
        if value.isascii() and value.isdecimal() and len(value) <= 10:
            number = int(value)
            if 0 < number < 2**31:
                return number
        return None


class LessonPlanFilterList(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    pagination_class = CustomPagination

    def post(self, request):
        encryped_header = ""
        if "encrypted" in request.headers.keys():
            encryped_header = request.headers.get("encrypted")

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        og_code = str(request.user.og_code)
        ordering = ('createdAt', 'id') if request_data.get('sort') == 'oldest' else ('-createdAt', '-id')
        lesson_plan_objs = LessonPlan.objects.filter(isActive=True, og_code=og_code).order_by(*ordering)
        admin = is_portal_admin(request.user)
        department = request_data.get("plan_scope") == "department" and has_department_menu(request.user, "/admin/lesson-plans")
        if department and not admin:
            lesson_plan_objs = lesson_plan_objs.filter(course_id__in=department_courses(request.user))
        if admin or department:
            if request_data.get("faculty_id"):
                lesson_plan_objs = lesson_plan_objs.filter(prepared_by=request_data["faculty_id"])
        else:
            lesson_plan_objs = lesson_plan_objs.filter(prepared_by=str(request.user.id))

        academic_year_id = request_data.get("academic_year_id")
        course_id = request_data.get("course_id")
        semester_id = request_data.get("semester_id")
        subject_id = request_data.get("subject_id")
        status = request_data.get("status")
        search = request_data.get("search")
        teaching_method = str(request_data.get('teaching_method') or '').strip()
        try:
            date_from = date.fromisoformat(request_data['date_from']) if request_data.get('date_from') else None
            date_to = date.fromisoformat(request_data['date_to']) if request_data.get('date_to') else None
        except (TypeError, ValueError):
            return self._filter_error(encryped_header, 'Enter valid dates for the lesson plan filters')
        if date_from and date_to and date_from > date_to:
            return self._filter_error(encryped_header, 'Date From must be on or before Date To')

        if academic_year_id not in (None, ""):
            lesson_plan_objs = lesson_plan_objs.filter(academic_year_id=academic_year_id)
        if course_id not in (None, ""):
            lesson_plan_objs = lesson_plan_objs.filter(course_id=course_id)
        if semester_id not in (None, ""):
            lesson_plan_objs = lesson_plan_objs.filter(semester_id=semester_id)
        if subject_id not in (None, ""):
            lesson_plan_objs = lesson_plan_objs.filter(subject_id=subject_id)
        if status not in (None, ""):
            lesson_plan_objs = lesson_plan_objs.filter(status=status)
        if search not in (None, ""):
            lesson_plan_objs = lesson_plan_objs.filter(
                  Q(title__icontains=search)
                | Q(teaching_methodology__icontains=search)
                | Q(objectives__icontains=search)
                | Q(subject_id__in=Subject.objects.filter(og_code=og_code, subject_name__icontains=search).values('id'))
            )

        if teaching_method or date_from or date_to:
            units = LessonPlanUnit.objects.filter(isActive=True, og_code=og_code)
            if date_from:
                units = units.annotate(filter_end=Coalesce('planned_end_date', 'planned_start_date')).filter(filter_end__gte=date_from)
            if date_to:
                units = units.annotate(filter_start=Coalesce('planned_start_date', 'planned_end_date')).filter(filter_start__lte=date_to)
            if teaching_method:
                units = units.filter(teaching_method__icontains=teaching_method)
            lesson_plan_objs = lesson_plan_objs.filter(pk__in=units.order_by().values('lesson_plan_id'))

        page = self.paginate_queryset(lesson_plan_objs)
        data = self._serialize_lesson_plans(page)
        response_ = self.get_paginated_response(data)
        response_["msg"] = "Lesson plan list found successfully" if data else "lesson plan not found"
        response_["n"] = 1 if data else 0

        if encryped_header == "1":
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata, status=200)
        return Response(response_, status=200)

    def _filter_error(self, encrypted, message):
        response = {'n': 0, 'msg': message, 'data': [], 'count': 0}
        if encrypted == '1':
            return Response(encrypt_data(json.dumps(response)), status=400)
        return Response(response, status=400)

    def _serialize_lesson_plans(self, lesson_plan_objs):
        lesson_plan_objs = list(lesson_plan_objs)
        faculty_ids = set()
        for plan in lesson_plan_objs:
            try:
                faculty_ids.add(UUID(plan.prepared_by))
            except (TypeError, ValueError):
                continue
        faculty_names = {(str(user.id), user.og_code): person_name(user) for user in UserAdmin.objects.filter(
            pk__in=faculty_ids, og_code__in={plan.og_code for plan in lesson_plan_objs},
        )}

        academic_year_ids = {
            obj.academic_year_id for obj in lesson_plan_objs if obj.academic_year_id
        }
        course_ids = {
            obj.course_id for obj in lesson_plan_objs if obj.course_id
        }
        semester_ids = {
            obj.semester_id for obj in lesson_plan_objs if obj.semester_id
        }
        subject_ids = {
            obj.subject_id for obj in lesson_plan_objs if obj.subject_id
        }
        lesson_plan_ids = [obj.id for obj in lesson_plan_objs]
        class_map = dict(ClassGroup.objects.filter(
            pk__in={obj.class_id for obj in lesson_plan_objs if obj.class_id},
        ).values_list('id', 'class_name'))

        academic_year_map = {
            obj.id: obj.academic_year_name
            for obj in AcademicYear.objects.filter(id__in=academic_year_ids)
        }
        course_map = {
            obj.id: obj.course_name
            for obj in Course.objects.filter(id__in=course_ids)
        }
        semester_map = {
            obj.id: obj.semester_name
            for obj in Semester.objects.filter(id__in=semester_ids)
        }
        subject_map = {
            obj.id: obj.subject_name
            for obj in Subject.objects.filter(id__in=subject_ids)
        }

        unit_map = {}
        for unit in LessonPlanUnit.objects.filter(
            lesson_plan_id__in=lesson_plan_ids,
            isActive=True,
        ).values(
            "lesson_plan_id",
            "planned_lectures",
            "completed_lectures",
            "planned_start_date",
            "planned_end_date",
            "teaching_method",
        ):
            summary = unit_map.setdefault(unit["lesson_plan_id"], {
                "unit_count": 0,
                "planned_lectures": 0,
                "completed_lectures": 0,
                "start_date": None,
                "end_date": None,
                "teaching_methods": set(),
            })
            summary["unit_count"] += 1
            summary["planned_lectures"] += unit["planned_lectures"] or 0
            summary["completed_lectures"] += float(unit["completed_lectures"] or 0)
            start = unit['planned_start_date'] or unit['planned_end_date']
            end = unit['planned_end_date'] or unit['planned_start_date']
            if start and (summary['start_date'] is None or start < summary['start_date']):
                summary['start_date'] = start
            if end and (summary['end_date'] is None or end > summary['end_date']):
                summary['end_date'] = end
            if unit['teaching_method']:
                summary['teaching_methods'].add(unit['teaching_method'])

        data = []
        for obj in lesson_plan_objs:
            summary = unit_map.get(obj.id, {
                "unit_count": 0,
                "planned_lectures": obj.total_planned_lectures or 0,
                "completed_lectures": 0,
            })
            planned_lectures = summary["planned_lectures"] or obj.total_planned_lectures or 0
            completed_lectures = summary["completed_lectures"]
            progress_percentage = 0

            
            if planned_lectures:
                progress_percentage = round((completed_lectures / planned_lectures) * 100, 2)
            if obj.semester_id in [1,2]:
                class_name='FY'
            elif obj.semester_id in [3,4]:
                class_name='SY'
            elif obj.semester_id in [5,6]:
                class_name='TY'
            else :
                class_name='NA'


            data.append({
                "id": obj.id,
                "academic_year_id": obj.academic_year_id,
                "academic_year_name": academic_year_map.get(obj.academic_year_id, ""),
                "course_id": obj.course_id,
                "course_name": course_map.get(obj.course_id, ""),
                "class_name": class_map.get(obj.class_id, class_name),
                "semester_id": obj.semester_id,
                "semester_name": semester_map.get(obj.semester_id, ""),
                "subject_id": obj.subject_id,
                "subject_name": subject_map.get(obj.subject_id, ""),
                "title": obj.title,
                "teaching_methodology": obj.teaching_methodology,
                "teaching_methods": sorted(summary.get('teaching_methods', ())),
                "planned_start_date": summary['start_date'].isoformat() if summary.get('start_date') else None,
                "planned_end_date": summary['end_date'].isoformat() if summary.get('end_date') else None,
                "prepared_by": obj.prepared_by,
                "faculty_name": faculty_names.get((obj.prepared_by, obj.og_code), ""),
                "approved_by": obj.approved_by,
                "objectives": obj.objectives,
                "references": obj.references,
                "total_planned_lectures": obj.total_planned_lectures,
                "unit_count": summary["unit_count"],
                "completed_lectures": completed_lectures,
                "progress_percentage": progress_percentage,
                "status": obj.status,
                "approved_at": obj.approved_at,
                "approval_remarks": obj.approval_remarks,
                "createdAt": obj.createdAt,
                "createdBy": obj.createdBy,
            })

        return data


class GetLessonPlanDetails(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encryped_header = ""
        if "encrypted" in request.headers.keys():
            encryped_header = request.headers.get("encrypted")

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        lesson_plan_id = positive_record_id(request_data.get("lesson_plan_id", request_data.get("id")))
        if lesson_plan_id is None:
            return self._respond(encryped_header, {
                "n": 0,
                "msg": "lesson plan id not found",
                "data": [],
            })

        plans = LessonPlan.objects.filter(
            id=lesson_plan_id,
            isActive=True,og_code=str(request.user.og_code),
        )
        if not is_portal_admin(request.user):
            own = Q(prepared_by=str(request.user.id))
            if has_department_menu(request.user, "/admin/lesson-plans"):
                own |= Q(course_id__in=department_courses(request.user))
            plans = plans.filter(own)
        lesson_plan_obj = plans.first()

        if lesson_plan_obj is None:
            return self._respond(encryped_header, {
                "n": 0,
                "msg": "lesson plan not found",
                "data": [],
            })

        data = self._serialize_lesson_plan(lesson_plan_obj)
        return self._respond(encryped_header, {
            "n": 1,
            "msg": "Lesson plan details found successfully",
            "data": data,
        })

    def _serialize_lesson_plan(self, obj):
        academic_year_obj = AcademicYear.objects.filter(id=obj.academic_year_id).first()
        course_obj = Course.objects.filter(id=obj.course_id).first()
        semester_obj = Semester.objects.filter(id=obj.semester_id).first()
        subject_obj = Subject.objects.filter(id=obj.subject_id).first()

        unit_objs = LessonPlanUnit.objects.filter(
            lesson_plan_id=obj.id,
            isActive=True,
        ).order_by("sequence_number", "unit_number", "id")

        units = []
        planned_lectures = 0
        completed_lectures = 0

        for unit in unit_objs:
            unit_planned_lectures = unit.planned_lectures or 0
            unit_completed_lectures = float(unit.completed_lectures or 0)
            unit_progress_percentage = 0
            if unit_planned_lectures:
                unit_progress_percentage = round(
                    (unit_completed_lectures / unit_planned_lectures) * 100,
                    2,
                )

            planned_lectures += unit_planned_lectures
            completed_lectures += unit_completed_lectures

            units.append({
                "id": unit.id,
                "lesson_plan_id": unit.lesson_plan_id,
                "unit_number": unit.unit_number,
                "unit_title": unit.unit_title,
                "topics": unit.topics,
                "planned_lectures": unit.planned_lectures,
                "completed_lectures": unit_completed_lectures,
                "progress_percentage": unit_progress_percentage,
                "planned_start_date": unit.planned_start_date,
                "planned_end_date": unit.planned_end_date,
                "reference": unit.reference,
                "teaching_method": unit.teaching_method,
                "co_mapping": unit.co_mapping,
                "remarks": unit.remarks,
                "sequence_number": unit.sequence_number,
                "createdAt": unit.createdAt,
                "createdBy": unit.createdBy,
            })

        progress_percentage = 0
        if planned_lectures:
            progress_percentage = round((completed_lectures / planned_lectures) * 100, 2)

        return {
            "id": obj.id,
            "academic_year_id": obj.academic_year_id,
            "academic_year_name": academic_year_obj.academic_year_name if academic_year_obj else "",
            "course_id": obj.course_id,
            "course_name": course_obj.course_name if course_obj else "",
            "semester_id": obj.semester_id,
            "semester_name": semester_obj.semester_name if semester_obj else "",
            "subject_id": obj.subject_id,
            "subject_name": subject_obj.subject_name if subject_obj else "",
            "title": obj.title,
            "teaching_methodology": obj.teaching_methodology,
            "prepared_by": obj.prepared_by,
            "approved_by": obj.approved_by,
            "objectives": obj.objectives,
            "references": obj.references,
            "total_planned_lectures": obj.total_planned_lectures,
            "unit_count": len(units),
            "completed_lectures": completed_lectures,
            "progress_percentage": progress_percentage,
            "status": obj.status,
            "approved_at": obj.approved_at,
            "approval_remarks": obj.approval_remarks,
            "createdAt": obj.createdAt,
            "createdBy": obj.createdBy,
            "units": units,
        }

    def _respond(self, encryped_header, response_):
        if encryped_header == "1":
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata, status=200)
        return Response(response_, status=200)


class DeleteLessonPlan(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encryped_header = ""
        if "encrypted" in request.headers.keys():
            encryped_header = request.headers.get("encrypted")

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        lesson_plan_id = positive_record_id(request_data.get("lesson_plan_id", request_data.get("id")))
        if lesson_plan_id is None:
            return self._respond(encryped_header, {
                "n": 0,
                "msg": "lesson plan id not found",
                "data": [],
            })

        plans = LessonPlan.objects.filter(
            id=lesson_plan_id,
            isActive=True,og_code=str(request.user.og_code),
        )
        if not is_portal_admin(request.user):
            own = Q(prepared_by=str(request.user.id))
            if has_department_menu(request.user, "/admin/lesson-plans"):
                own |= Q(course_id__in=department_courses(request.user))
            plans = plans.filter(own)
        lesson_plan_obj = plans.first()

        if lesson_plan_obj is None:
            return self._respond(encryped_header, {
                "n": 0,
                "msg": "lesson plan not found",
                "data": [],
            })

        with transaction.atomic():
            lesson_plan_obj = plans.select_for_update().first()
            if lesson_plan_obj is None or LessonPlanExecution.objects.filter(
                lesson_plan_id=lesson_plan_id, isActive=True, og_code=request.user.og_code,
            ).exists():
                return self._respond(encryped_header, {
                    "n": 0, "msg": "A lesson plan with recorded lectures cannot be removed.", "data": [],
                })
            lesson_plan_obj.isActive = False
            lesson_plan_obj.updatedBy = str(request.user.id)
            lesson_plan_obj.save()

            LessonPlanUnit.objects.filter(
                lesson_plan_id=lesson_plan_obj.id,
                isActive=True,og_code=str(request.user.og_code),
            ).update(isActive=False, updatedBy=str(request.user.id))

            LessonPlanExecution.objects.filter(
                lesson_plan_id=lesson_plan_obj.id,
                isActive=True,og_code=str(request.user.og_code),
            ).update(isActive=False, updatedBy=str(request.user.id))

        return self._respond(encryped_header, {
            "n": 1,
            "msg": "Lesson plan deleted successfully",
            "data": [],
        })

    def _respond(self, encryped_header, response_):
        if encryped_header == "1":
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata, status=200)
        return Response(response_, status=200)

class GetDepartmentStaffList(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    pagination_class = CustomPagination

    def post(self,request):
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
        og_code = str(request.user.og_code)
        
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        facultyobj = UserAdmin.objects.filter(isActive=True, og_code=og_code).filter(
            Q(role=5) | Q(role__isnull=True, user_type=5)
        )
        if request.user.role == 3:
            college_id = current_college() or request.user.college_id or str(request.user.pk)
            facultyobj = facultyobj.filter(college_id=college_id)

        faculty_sub_role = getattr(self, "faculty_sub_role", None) or request_data.get("faculty_sub_role")
        if faculty_sub_role is not None and faculty_sub_role != "":
            facultyobj = facultyobj.filter(faculty_sub_role=str(faculty_sub_role).upper())

        department_id = request_data.get("department_id")
        if department_id not in (None, ""):
            facultyobj = facultyobj.filter(department_id=department_id)

        academic_year_id = request_data.get("academic_year_id")
        allocation_count = Value(0, output_field=IntegerField())
        if academic_year_id not in (None, ""):
            counts = FacultyCourseAllocation.objects.filter(
                faculty_id=Cast(OuterRef("id"), CharField()), academic_year_id=academic_year_id,
                isActive=True, og_code=og_code,
            )
            if request_data.get("course_id"):
                counts = counts.filter(course_id=request_data["course_id"])
            if request_data.get("class_id"):
                counts = counts.filter(Q(class_id=request_data["class_id"]) | Q(class_id__isnull=True))
            if request_data.get("semester_id"):
                counts = counts.filter(Q(semester_id=request_data["semester_id"]) | Q(semester_id__isnull=True))
            counts = counts.order_by().values("faculty_id").annotate(total=Count("subject_id", distinct=True))
            allocation_count = Coalesce(Subquery(counts.values("total")[:1]), 0)

        facultyobj = facultyobj.annotate(allocation_count=allocation_count)
        search = (request_data.get("search") or "").strip()
        if search:
            facultyobj = facultyobj.annotate(full_name=Concat("first_name", Value(" "), "last_name")).filter(
                Q(employee_code__icontains=search) | Q(full_name__icontains=search)
            )
        sort_fields = {
            "code": ("employee_code", "-id"),
            "name": ("first_name", "last_name", "-id"),
            "allocated": ("allocation_count", "-id"),
        }
        facultyobj = facultyobj.order_by(*sort_fields.get(request_data.get("sort"), ("-id",)))
        page4 = self.paginate_queryset(facultyobj)
        counts_by_id = {str(faculty.id): faculty.allocation_count for faculty in page4}
        staff_fields = ("id", "first_name", "middle_name", "last_name", "name", "employee_code", "department_id")
        faculty_data = [
            {field: getattr(member, field) for field in staff_fields} for member in page4
        ]
        for i in faculty_data:
            i["id"] = str(i["id"])
            i['allocated_courses_count'] = counts_by_id[i['id']]



            department_object = Department.objects.filter(id=i['department_id'],og_code=str(request.user.og_code)).first()
            if department_object is not None:
                i['department_name'] = department_object.department_name
            else:
                i['department_name'] = ""


            if i['name'] == '' or i['name'] is None:
                i['name']=" ".join(filter(None, (i["first_name"], i["last_name"])))


        response_={
                    "n": 1,
                    "msg": 'Faculty list found successfully',
                    "data": faculty_data,
                    "count":self.paginator.page.paginator.count,
                }
        if encryped_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)
        
class FacultyAllocationFilters(serializers.Serializer):
    faculty_id = serializers.UUIDField()
    course_id = serializers.IntegerField(min_value=1)
    academic_year_id = serializers.IntegerField(min_value=1)
    semester_id = serializers.IntegerField(min_value=1, required=False)
    class_id = serializers.IntegerField(min_value=1, required=False)


class FacultyAllocationView(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def result(self, request, success, message, data=None):
        response = {"n": int(success), "msg": message, "data": [] if data is None else data}
        if request.headers.get("encrypted") == "1":
            return Response(encrypt_data(json.dumps(convert_decimals_to_float(response))))
        return Response(response)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        filters = FacultyAllocationFilters(data=request_data)
        if not filters.is_valid():
            field, messages = next(iter(filters.errors.items()))
            return self.result(request, False, f"{field}: {messages[0]}")

        scope = filters.validated_data.copy()
        semester_id = scope.pop("semester_id", None)
        class_id = scope.pop("class_id", None)
        scope["faculty_id"] = str(scope["faculty_id"])
        scope["og_code"] = str(request.user.og_code)
        if class_id is not None and not AcademicYear.objects.filter(pk=scope["academic_year_id"], og_code=scope["og_code"], isActive=True).exists():
            return self.result(request, False, "Academic year not found")
        if class_id is not None and (semester_id is None or not self.class_matches(scope, class_id, semester_id)):
            return self.result(request, False, "Class does not belong to the selected course and semester")
        return self.handle_allocation(request, request_data, scope, semester_id, class_id)

    def class_matches(self, scope, class_id, semester_id):
        return class_id in self.classes_for_semester(scope, semester_id)

    def classes_for_semester(self, scope, semester_id):
        linked = CourseClass.objects.filter(course_id=scope["course_id"], og_code=scope["og_code"], isActive=True)
        groups = ClassGroup.objects.filter(pk__in=linked.values("class_id"), og_code=scope["og_code"], isActive=True)
        return {group.id for group in groups if str(semester_id) in map(str, group.semester_ids or [])}

    def semester_subjects(self, scope, semester_id, class_id=None):
        mappings = CourseSubjects.objects.filter(
            course_id=scope["course_id"], og_code=scope["og_code"],
            semester_no=semester_id, isActive=True,
        )
        if class_id is not None:
            mappings = mappings.filter(Q(class_id=class_id) | Q(class_id__isnull=True))
        return mappings.values_list("subject_id", flat=True)


class AllocateSubjectsToFaculty(FacultyAllocationView):
    def handle_allocation(self, request, request_data, scope, semester_id, class_id):
        raw_ids = request_data.get("subject_ids")
        if raw_ids in (None, ""):
            return self.result(request, False, "Please provide subject IDs")

        subject_ids = raw_ids if isinstance(raw_ids, list) else [raw_ids]
        subject_ids = [subject_id for subject_id in subject_ids if subject_id not in (None, "")]
        try:
            subject_ids = serializers.ListField(
                child=serializers.IntegerField(min_value=1)
            ).run_validation(subject_ids)
        except serializers.ValidationError:
            return self.result(request, False, "Invalid subject IDs")

        with transaction.atomic():
            course = Course.objects.select_for_update().filter(
                pk=scope["course_id"], og_code=scope["og_code"], isActive=True,
            ).first()
            if course is None:
                return self.result(request, False, "Course not found")

            other_allocations = FacultyCourseAllocation.objects.filter(
                course_id=scope["course_id"], academic_year_id=scope["academic_year_id"],
                og_code=scope["og_code"], isActive=True, subject_id__in=subject_ids,
            ).exclude(faculty_id=scope["faculty_id"])
            if semester_id is not None:
                other_allocations = other_allocations.filter(Q(semester_id=semester_id) | Q(semester_id__isnull=True))
            if class_id is not None:
                other_allocations = other_allocations.filter(Q(class_id=class_id) | Q(class_id__isnull=True))
            if other_allocations.exists():
                return self.result(request, False, "One or more selected subjects are already allocated to another faculty member")

            faculty = UserAdmin.objects.select_for_update().filter(
                id=scope["faculty_id"], og_code=scope["og_code"], isActive=True,
            ).first()
            if faculty is None:
                return self.result(request, False, "Faculty member not found")

            faculty_allocations = FacultyCourseAllocation.objects.filter(**scope, isActive=True)
            semesters = [semester_id] if semester_id else list(CourseSubjects.objects.filter(
                course_id=scope["course_id"], og_code=scope["og_code"], isActive=True,
                semester_no__isnull=False,
            ).order_by().values_list("semester_no", flat=True).distinct())
            previous = {semester: self.assigned_subjects(faculty_allocations, scope, semester) for semester in semesters}

            allocations = FacultyCourseAllocation.objects.filter(**scope, class_id__isnull=True)
            if class_id is not None:
                response = self.save_class_allocation(request, scope, semester_id, class_id, subject_ids)
                if self.exceeds_limit(faculty_allocations, scope, previous):
                    transaction.set_rollback(True)
                    return self.limit_response(request)
                return response
            if semester_id is None:
                allocations.filter(isActive=True).update(isActive=False)
            else:
                semester_subjects = self.semester_subjects(scope, semester_id)
                valid_ids = set(Subject.objects.filter(
                    pk__in=semester_subjects, og_code=scope["og_code"], isActive=True,
                ).values_list("pk", flat=True))
                if not valid_ids.issuperset(subject_ids):
                    return self.result(request, False, "One or more subjects are not in the selected semester")

                # Legacy allocations applied wherever their subject was mapped.
                # Keep their effect in other semesters before saving this semester.
                legacy = allocations.filter(
                    semester_id__isnull=True, isActive=True, subject_id__in=semester_subjects,
                )
                other_mappings = CourseSubjects.objects.filter(
                    course_id=scope["course_id"], og_code=scope["og_code"], isActive=True,
                    subject_id__in=legacy.values("subject_id"), semester_no__isnull=False,
                ).exclude(semester_no=semester_id).order_by().values_list("subject_id", "semester_no").distinct()
                for subject_id, other_semester_id in other_mappings:
                    FacultyCourseAllocation.objects.update_or_create(
                        **scope, subject_id=subject_id, semester_id=other_semester_id, class_id=None,
                        defaults={"isActive": True},
                    )
                legacy.update(isActive=False)
                allocations.filter(semester_id=semester_id, isActive=True).exclude(
                    subject_id__in=subject_ids
                ).update(isActive=False)

            for subject_id in set(subject_ids):
                FacultyCourseAllocation.objects.update_or_create(
                    **scope, semester_id=semester_id, subject_id=subject_id, class_id=None, defaults={"isActive": True},
                )

            if (not semesters and len(set(subject_ids)) > 2) or self.exceeds_limit(faculty_allocations, scope, previous):
                transaction.set_rollback(True)
                return self.limit_response(request)

        return self.result(request, True, "Subject allocations saved successfully")

    def assigned_subjects(self, allocations, scope, semester):
        return set(allocations.filter(
            Q(semester_id=semester) | Q(semester_id__isnull=True),
            subject_id__in=self.semester_subjects(scope, semester),
        ).values_list("subject_id", flat=True))

    def exceeds_limit(self, allocations, scope, previous):
        for semester, before in previous.items():
            after = self.assigned_subjects(allocations, scope, semester)
            if len(after) > 2 and after - before:
                return True
        return False

    def limit_response(self, request):
        return self.result(request, False, "A faculty member can have at most two subjects per course, semester, and academic year across all classes")

    def save_class_allocation(self, request, scope, semester_id, class_id, subject_ids):
        valid_ids = set(self.semester_subjects(scope, semester_id, class_id))
        if not valid_ids.issuperset(subject_ids):
            return self.result(request, False, "One or more subjects are not in the selected semester")

        # Materialize legacy course-wide grants before changing one class.
        allocations = FacultyCourseAllocation.objects.filter(**scope, isActive=True)
        legacy = list(allocations.filter(
            Q(class_id__isnull=True) | Q(semester_id__isnull=True),
            Q(semester_id=semester_id) | Q(semester_id__isnull=True),
            Q(class_id=class_id) | Q(class_id__isnull=True),
            subject_id__in=valid_ids,
        ))
        for grant in legacy:
            semesters = [grant.semester_id] if grant.semester_id else CourseSubjects.objects.filter(
                course_id=scope["course_id"], og_code=scope["og_code"], isActive=True,
                subject_id=grant.subject_id, semester_no__isnull=False,
            ).values_list("semester_no", flat=True).distinct()
            for candidate_semester in semesters:
                classes = [grant.class_id] if grant.class_id else self.classes_for_semester(scope, candidate_semester)
                for candidate_class in classes:
                    if not self.semester_subjects(scope, candidate_semester, candidate_class).filter(subject_id=grant.subject_id).exists():
                        continue
                    FacultyCourseAllocation.objects.update_or_create(
                        **scope, semester_id=candidate_semester, class_id=candidate_class,
                        subject_id=grant.subject_id, defaults={"isActive": True},
                    )
        allocations.filter(pk__in=[grant.pk for grant in legacy]).update(isActive=False)
        allocations.filter(semester_id=semester_id, class_id=class_id).exclude(subject_id__in=subject_ids).update(isActive=False)
        for subject_id in set(subject_ids):
            FacultyCourseAllocation.objects.update_or_create(
                **scope, semester_id=semester_id, class_id=class_id, subject_id=subject_id,
                defaults={"isActive": True},
            )
        return self.result(request, True, "Subject allocations saved successfully")


class GetAllocatedSubjectsOfFaculty(FacultyAllocationView):
    def handle_allocation(self, request, request_data, scope, semester_id, class_id):
        if not UserAdmin.objects.filter(
            id=scope["faculty_id"], og_code=scope["og_code"], isActive=True,
        ).exists():
            return self.result(request, False, "Faculty member not found")

        allocations = FacultyCourseAllocation.objects.filter(**scope, isActive=True)
        if semester_id is not None:
            allocations = allocations.filter(
                Q(semester_id=semester_id) | Q(semester_id__isnull=True),
                subject_id__in=self.semester_subjects(scope, semester_id, class_id),
            )
        if class_id is not None:
            allocations = allocations.filter(Q(class_id=class_id) | Q(class_id__isnull=True))
        subjects = Subject.objects.filter(
            pk__in=allocations.values("subject_id"), og_code=scope["og_code"], isActive=True,
        )
        return self.result(request, True, "Subjects found successfully", SubjectSerializer(subjects, many=True).data)


class FacultySubjectAllocationStatus(FacultyAllocationView):
    def post(self, request):
        data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        if not is_portal_admin(request.user) and getattr(request.user, "role", None) != 5:
            return self.result(request, False, "Staff access required")
        fields = FacultyAllocationFilters(data={**data, "faculty_id": request.user.id})
        if not fields.is_valid() or not all(fields.validated_data.get(key) for key in ("class_id", "semester_id")):
            return self.result(request, False, "Select academic year, course, class, and semester")
        scope = fields.validated_data
        class_id = scope["class_id"]
        semester_id = scope["semester_id"]
        scope["og_code"] = str(request.user.og_code)
        if not self.class_matches(scope, class_id, semester_id):
            return self.result(request, False, "Class does not belong to the selected course and semester")
        allocations = FacultyCourseAllocation.objects.filter(
            Q(semester_id=semester_id) | Q(semester_id__isnull=True),
            Q(class_id=class_id) | Q(class_id__isnull=True),
            academic_year_id=scope["academic_year_id"], course_id=scope["course_id"],
            og_code=scope["og_code"], isActive=True,
        )
        owners = {}
        for subject_id, faculty_id in allocations.values_list("subject_id", "faculty_id"):
            owners.setdefault(subject_id, set()).add(faculty_id)
        subjects = Subject.objects.filter(
            id__in=self.semester_subjects(scope, semester_id, class_id), og_code=scope["og_code"], isActive=True,
        ).order_by("subject_name", "id")
        rows = [{**subject, "faculty_ids": sorted(owners.get(subject["id"], []))}
                for subject in SubjectSerializer(subjects, many=True).data]
        return self.result(request, True, "Allocation status loaded", rows)


class GetLessonPlanUnitsForTheDay(GenericAPIView):
    
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        

        date = request_data.get('date_str') or request_data.get('date')
        academic_year_id =  request_data.get('academic_year_id')
        course_id =  request_data.get('course_id')
        class_id =  request_data.get('class_id')
        semester_id =  request_data.get('semester_id')
        subject_id = request_data.get('subjectid') or request_data.get('subject_id')



        msg = ""
        validation_status = True

        if date in (None, ''):
            msg = 'date is required'
            validation_status = False
        elif academic_year_id in (None, ''):
            msg = 'academic_year_id is required'
            validation_status = False
        elif course_id in (None, ''):
            msg = 'course_id is required'
            validation_status = False
        elif class_id in (None, ''):
            msg = 'class_id is required'
            validation_status = False
        elif semester_id in (None, ''):
            msg = 'semester is required'
            validation_status = False
        elif subject_id in (None, ''):
            msg = 'subject_id is required'
            validation_status = False
        


        if not validation_status:
            response_ = {"n": 0, "msg": msg, "data": []}
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            return Response(response_, status=200)


        og_code = str(request.user.og_code)
        owner = str(request.user.id)
        slot_id = request_data.get("timetable_slot_id")
        if str(slot_id).isdigit():
            try:
                lecture_day = datetime.strptime(str(date), "%Y-%m-%d").date()
            except ValueError:
                return Response({"n": 0, "msg": "Select a valid lecture date.", "data": []})
            covered = covers_for_day(og_code, lecture_day).filter(
                slot_id=slot_id, adjacent_faculty_id=owner,
            ).first()
            if covered:
                owner = covered.primary_faculty_id
        lesson_plan_obj = LessonPlan.objects.filter(
            prepared_by=owner, academic_year_id=academic_year_id, course_id=course_id,
            class_id=class_id, semester_id=semester_id, subject_id=subject_id, isActive=True, og_code=og_code,
        )
        if not lesson_plan_obj.exists():
            response_ = {"n": 0, "msg": 'Lesson Plan not found', "data": []}
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            return Response(response_, status=200)

        
        units_objs = (
            LessonPlanUnit.objects.filter(
                lesson_plan_id__in=lesson_plan_obj.values_list('id', flat=True),
                isActive=True,
                og_code=str(request.user.og_code),
            )
            .annotate(
                status_order=Case(
                    When(status="INCOMPLETE", then=Value(0)),
                    When(status="PENDING", then=Value(1)),
                    When(status="COMPLETE", then=Value(2)),
                    default=Value(3),
                    output_field=IntegerField(),
                )
            )
            .order_by(
                'status_order',
                'unit_number',
                'sequence_number',
                F('planned_start_date').asc(nulls_last=True),
                'id',
            )
        )



        unit_data = LessonPlanUnitSerializer(units_objs, many=True).data
        conducted_counts = {
            row['lesson_plan_unit_id']: row['conducted']
            for row in LessonPlanExecution.objects.filter(
                lesson_plan_unit_id__in=[unit['id'] for unit in unit_data],
                lecture_entry_id__isnull=False, isActive=True, og_code=og_code,
            ).order_by().values('lesson_plan_unit_id').annotate(conducted=Count('lecture_entry_id', distinct=True))
        }
        
        lesson_query = LessonPlan.objects.filter(isActive=True,og_code=str(request.user.og_code))
        academic_year_query = AcademicYear.objects.filter(isActive=True,og_code=str(request.user.og_code))
        course_query = Course.objects.filter(isActive=True,og_code=str(request.user.og_code))
        class_query = ClassGroup.objects.filter(isActive=True,og_code=str(request.user.og_code))
        semester_query = Semester.objects.filter(isActive=True,)
        subject_query = Subject.objects.filter(isActive=True,og_code=str(request.user.og_code))
        
        for i in unit_data:
            i['conducted_lectures'] = conducted_counts.get(i['id'], 0)
            lesson_obj=lesson_query.filter(id=i['lesson_plan_id']).first()
            if lesson_obj is not None:
                i['academic_year_id']=lesson_obj.academic_year_id
                i['course_id']=lesson_obj.course_id
                i['class_id']=lesson_obj.class_id
                i['semester_id']=lesson_obj.semester_id
                i['subject_id']=lesson_obj.subject_id

                academic_obj=academic_year_query.filter(id=i['academic_year_id']).first()
                if academic_obj is not None:
                    i['academic_year_name']=academic_obj.academic_year_name
                else:
                    i['academic_year_name']=''


                course_obj=course_query.filter(id=i['course_id']).first()
                if course_obj is not None:
                    i['course_name']=course_obj.course_name
                else:
                    i['course_name']=''
                class_obj=class_query.filter(id=i['class_id']).first()
                if class_obj is not None:
                    i['class_name']=class_obj.class_name
                else:
                    i['class_name']=''

                semester_obj=semester_query.filter(id=i['semester_id']).first()
                if semester_obj is not None:
                    i['semester_name']=semester_obj.semester_name
                else:
                    i['semester_name']=''

                subject_obj=subject_query.filter(id=i['subject_id']).first()
                if subject_obj is not None:
                    i['subject_name']=subject_obj.subject_name
                else:
                    i['subject_name']=''

                i['prepared_by']= str(request.user.id)
                i['prepared_by_name']= str(request.user.name)
                i['title']= lesson_obj.title
                i['teaching_methodology'] = lesson_obj.teaching_methodology
                i['objectives'] = lesson_obj.objectives
                i['references'] = lesson_obj.references
            else:
                i['academic_year_id']=''
                i['academic_year_name']=''
                i['course_id']=''
                i['course_name']=''
                i['class_id']=''
                i['class_name']=''
                i['semester_id']=''
                i['semester_name']=''
                i['prepared_by']= str(request.user.id)
                i['prepared_by_name']= str(request.user.name)
                i['subject_id']=''
                i['subject_name']=''
                i['title']= ''
                i['teaching_methodology'] = ''
                i['objectives'] =''
                i['references'] = ''




        response_={
                    "n": 1,
                    "msg": 'Faculty Lesson plan units list found successfully',
                    "data": unit_data,
                }
        if encrypted_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)














