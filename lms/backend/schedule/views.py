from .models import BatchTeacher
from .leave_cover import assigned_slot_filter, teacher_filter, teaches, subject_for_day, covers_for_day
from .models import VisitingLecture
import uuid
from collections import defaultdict
from django.db import transaction
from django.shortcuts import render
from rest_framework.response import Response
from rest_framework.generics import GenericAPIView
from .models import *
from .serializers import *
from lms.settings import *
from django.contrib.auth.hashers import make_password,check_password
from adminauth.jwt import *
from adminauth.portal import is_portal_admin, person_name
from adminauth.access_policy import department_courses, has_department_menu
from helpers.college_scope import current_scope
from helpers.validations import *
from rest_framework import permissions
from course.models import *
from course.serializers import SubjectSerializer
from master.models import ClassGroup, AcademicYear, Department, Semester
from master.serializers import ClassGroupSerializer
# Create your views here.
from django.db.models import CharField, Count, OuterRef, Q, Subquery
from django.db.models.functions import Cast
from django.core.exceptions import ValidationError
from candidate.models import *
from candidate.serializers import *

from enrollments.models import *
from enrollments.serializers import *
from adminauth.serializers import *
from attendance.models import *
from attendance.serializers import *
from datetime import date, datetime, timedelta
from django.utils import timezone

def resolve_faculty_name(faculty_id):
    if faculty_id in (None, ''):
        return ""

    faculty_value = str(faculty_id).strip()
    if not faculty_value:
        return ""

    try:
        uuid.UUID(faculty_value)
    except (AttributeError, TypeError, ValueError):
        return ""

    faculty_obj = UserAdmin.objects.filter(id=faculty_value, isActive=True).first()
    if faculty_obj is None:
        return ""

    if getattr(faculty_obj, 'user_type', None) == 5:
        return f"{faculty_obj.first_name or ''} {faculty_obj.last_name or ''}".strip()
    return faculty_obj.name or ""


def calculate_days_difference(start_date_str, end_date_str):
    # Convert string dates to date objects
    start_date = date.fromisoformat(start_date_str)
    end_date = date.fromisoformat(end_date_str)
    # Calculate the difference in days
    delta_days = (end_date - start_date).days
    # Ensure at least one day is counted
    return max(delta_days, 0) + 1

def get_dates_from_range(start_date, end_date):
    """
    Generate a list of dates between start_date and end_date (inclusive) in yyyy-mm-dd format.
    
    Args:
        start_date (str): Start date in yyyy-mm-dd format
        end_date (str): End date in yyyy-mm-dd format
    
    Returns:
        list: List of dates in yyyy-mm-dd format
    """
    date_list = []
    
    # Convert string dates to datetime objects
    start = datetime.strptime(start_date, "%Y-%m-%d")
    end = datetime.strptime(end_date, "%Y-%m-%d")
    
    # Handle case where start date is after end date
    if start > end:
        raise ValueError("Start date cannot be after end date")
    
    # Generate dates
    current_date = start
    while current_date <= end:
        date_list.append(current_date.strftime("%Y-%m-%d"))
        current_date += timedelta(days=1)
    
    return date_list
def process_time_ranges(start_date, end_date, start_time, end_time):
    """
    Process time ranges where if start_time > end_time, end date becomes next day
    
    Args:
        start_date (str): Start date in yyyy-mm-dd format
        end_date (str): End date in yyyy-mm-dd format
        start_time (str): Start time in HH:MM format
        end_time (str): End time in HH:MM format
    
    Returns:
        list: List of dictionaries with start and end datetime strings
    """
    result = []
    dates_range = get_dates_from_range(start_date, end_date)
    
    for date_str in dates_range:
        date_obj = datetime.strptime(date_str, "%Y-%m-%d")
        
        # Parse times
        start_dt = datetime.strptime(f"{date_str} {start_time}", "%Y-%m-%d %H:%M")
        end_dt = datetime.strptime(f"{date_str} {end_time}", "%Y-%m-%d %H:%M")
        
        if start_time > end_time:
            # If start time is later than end time, end is next day
            end_dt += timedelta(days=1)
        
        result.append({
            "start": start_dt.strftime("%Y-%m-%d %H:%M"),
            "end": end_dt.strftime("%Y-%m-%d %H:%M"),
            "date": date_str
        })
    
    return result

class AddSchedule(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def post(self,request):

        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        
        msg=''
        validation_status=True
        
        course_ids=json.loads(request_data.get('course_ids'))
        if course_ids is None or course_ids =='':
            msg="Please provide course ids"
            validation_status=False 

        request_data['course_ids']=course_ids
        
        college_ids=json.loads(request_data.get('college_ids'))
        if college_ids is None or college_ids =='':
            msg="Please provide college ids"
            validation_status=False 
            
        request_data['college_ids']=college_ids
            

        
        start_date=request_data.get('start_date')#yyyy-mm-dd
        if start_date is None or start_date =='':
            msg="Please provide schedule start date "
            validation_status=False 
        else:
            try:
                start_date_d = datetime.strptime(start_date, '%Y-%m-%d').date()
                today = datetime.now().date()
                if start_date_d <= today:
                    msg = "Start date must be in the future"
                    validation_status = False
            except ValueError:
                msg = "Invalid start date format. Please use YYYY-MM-DD format"
                validation_status = False
            
            
        end_date=request_data.get('end_date') #yyyy-mm-dd
        if end_date is None or end_date =='':
            msg="Please provide schedule end date "
            validation_status=False 
        else:
            try:
                end_date_d = datetime.strptime(end_date, '%Y-%m-%d').date()
                today = datetime.now().date()
                if end_date_d <= today:
                    msg = "End date must be in the future"
                    validation_status = False
                
                # Additional check if start_date is valid and end_date is before start_date
                if validation_status and 'start_date' in locals() and end_date_d < start_date_d:
                    msg = "End date cannot be before start date"
                    validation_status = False
            except ValueError:
                msg = "Invalid end date format. Please use YYYY-MM-DD format"
                validation_status = False    
            
        start_time=request_data.get('start_time')
        if start_time is None or start_time =='':
            msg="Please provide schedule start time "
            validation_status=False 
            
        end_time=request_data.get('end_time')
        if end_time is None or end_time =='':
            msg="Please provide schedule end time "
            validation_status=False 
            
        max_capacity=request_data.get('max_capacity')
        if max_capacity is None or max_capacity =='':
            msg="Please provide schedule max capacity "
            validation_status=False 
            
        branch_id=request_data.get('branch_id')
        # if branch_id is None or branch_id =='':
        #     msg="Please provide branch id"
        #     validation_status=False 
            
        mode=request_data.get('mode')
        if mode is None or mode =='':
            msg="Please provide mode"
            validation_status=False 
            
        schedulename=request_data.get('schedulename')
        if schedulename is None or schedulename =='':
            msg="Please provide schedule name"
            validation_status=False 

        already_exists_schedule=Schedule.objects.filter(start_date=start_date,end_date=end_date,course_ids__in=course_ids,mode=mode,isActive=True).first()
        if already_exists_schedule is not None:
            msg="Schedule for this date range  is already exists"
            validation_status=False 


        if validation_status:
            # already_exists=


            serializer=ScheduleSerializer(data=request_data)
            if serializer.is_valid():
                serializer.save()
                response_={
                        "n": 1,
                        "msg": 'New Schedule added successfully',
                        "data":''                     
                    }
                if encrypted_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
            else:
                first_key, first_value = next(iter(serializer.errors.items()))
                response_={
                            "n": 0,
                            "msg": first_key+' : '+ first_value[0],
                            "data":serializer.errors                    
                        }
                if encrypted_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)



class LectureTypeDropdown(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        template_id = request_data.get('template_id')
        if template_id in (None, ''):
            response_ = {"n": 0, "msg": "template_id not provided", "data": []}
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            return Response(response_, status=200)

        lecture_types = list(
            TimetableSlot.objects.filter(timetable_template_id=template_id, isActive=True)
            .values_list('lecture_type', flat=True).distinct()
        )

        data = [{"id": i + 1, "name": lt} for i, lt in enumerate(lecture_types)]
        response_ = {"n": 1, "msg": "Lecture type list found successfully", "data": data}
        if encrypted_header == "1":
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata, status=200)
        return Response(response_, status=200)


class SubjectDropdown(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        template_id = request_data.get('template_id')
        if template_id in (None, ''):
            response_ = {"n": 0, "msg": "template_id not provided", "data": []}
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            return Response(response_, status=200)

        course_ids = list(
            TimetableSlot.objects.filter(timetable_template_id=template_id, isActive=True)
            .values_list('course_id', flat=True).distinct()
        )
        if not course_ids:
            response_ = {"n": 0, "msg": "No courses found for this template", "data": []}
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            return Response(response_, status=200)

        subject_ids = list(
            CourseSubjects.objects.filter(course_id__in=course_ids, isActive=True)
            .values_list('subject_id', flat=True).distinct()
        )
        subjectlistobj = Subject.objects.filter(isActive=True, status=True, id__in=subject_ids).order_by('subject_name')
        if subjectlistobj.exists():
            serializer = SubjectSerializer(subjectlistobj, many=True)
            response_ = {"n": 1, "msg": "Subject list found successfully", "data": serializer.data}
        else:
            response_ = {"n": 0, "msg": "Subject not found", "data": []}

        if encrypted_header == "1":
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata, status=200)
        return Response(response_, status=200)


class FacultyDropdown(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        template_id = request_data.get('template_id')
        if template_id in (None, ''):
            response_ = {"n": 0, "msg": "template_id not provided", "data": []}
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            return Response(response_, status=200)

        raw_faculty_ids = list(
            TimetableSlot.objects.filter(timetable_template_id=template_id, isActive=True)
            .exclude(faculty_id__isnull=True).exclude(faculty_id='')
            .values_list('faculty_id', flat=True).distinct()
        )
        faculty_ids = []
        for fid in raw_faculty_ids:
            try:
                faculty_ids.append(uuid.UUID(str(fid)))
            except (AttributeError, TypeError, ValueError):
                pass
        faculty_objs = UserAdmin.objects.filter(id__in=faculty_ids, isActive=True).order_by('first_name', 'last_name')

        data = []
        for f in faculty_objs:
            full_name = f"{f.first_name or ''} {f.last_name or ''}".strip()
            data.append({
                "id": str(f.id),
                "name": full_name,
                "email": f.email or "",
                "employee_code": f.employee_code or "",
                "department_id": f.department_id,
            })

        response_ = {"n": 1, "msg": "Faculty list found successfully", "data": data}
        if encrypted_header == "1":
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata, status=200)
        return Response(response_, status=200)


class LocationDropdown(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        template_id = request_data.get('template_id')
        if template_id in (None, ''):
            response_ = {"n": 0, "msg": "template_id not provided", "data": []}
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            return Response(response_, status=200)

        room_numbers = list(
            TimetableSlot.objects.filter(timetable_template_id=template_id, isActive=True)
            .exclude(room_number__isnull=True).exclude(room_number='')
            .values_list('room_number', flat=True).distinct()
        )

        data = [{"id": i + 1, "name": rn} for i, rn in enumerate(room_numbers)]
        response_ = {"n": 1, "msg": "Location list found successfully", "data": data}
        if encrypted_header == "1":
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata, status=200)
        return Response(response_, status=200)


class UpdateSchedule(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def post(self,request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        
        msg=''
        validation_status=True
        data=request_data.copy()

        schedule_id=request_data.get('schedule_id')
        if schedule_id is None or schedule_id =='':
            msg="Please provide schedule id"
            validation_status=False 
        
        
        course_ids=list(json.loads(request_data.get('course_ids')))
        if course_ids is None or course_ids =='':
            msg="Please provide course ids"
            validation_status=False 

        request_data['course_ids']=course_ids
        college_ids=json.loads(request_data.get('college_ids'))
        if college_ids is None or college_ids =='':
            msg="Please provide college ids"
            validation_status=False 
            
        request_data['college_ids']=college_ids


        start_date=request_data.get('start_date')
        if start_date is None or start_date =='':
            msg="Please provide schedule start date "
            validation_status=False 
            
            
            
        end_date=request_data.get('end_date')
        if end_date is None or end_date =='':
            msg="Please provide schedule end date "
            validation_status=False 
            
            
        start_time=request_data.get('start_time')
        if start_time is None or start_time =='':
            msg="Please provide schedule start time "
            validation_status=False 
            
        end_time=request_data.get('end_time')
        if end_time is None or end_time =='':
            msg="Please provide schedule end time "
            validation_status=False 
            
        max_capacity=request_data.get('max_capacity')
        if max_capacity is None or max_capacity =='':
            msg="Please provide schedule max capacity "
            validation_status=False 
            
        # branch_id=request_data.get('branch_id')
        # if branch_id is None or branch_id =='':
        #     msg="Please provide branch id"
        #     validation_status=False 
            
        mode=request_data.get('mode')
        if mode is None or mode =='':
            msg="Please provide mode"
            validation_status=False 
        
        
        schedulename=request_data.get('schedulename')
        if schedulename is None or schedulename =='':
            msg="Please provide schedule name"
            validation_status=False 
        already_exists_schedule=Schedule.objects.filter(start_date=start_date,end_date=end_date,course_ids__in=course_ids,mode=mode,isActive=True).exclude(id=schedule_id).first()
        if already_exists_schedule is not None:
            msg="Schedule for this date range  is already exists"
            validation_status=False 



        if validation_status:
            schedule_obj=Schedule.objects.filter(id=schedule_id,isActive=True).first()
            if schedule_obj is not None:
                
                
                serializer=ScheduleSerializer(schedule_obj,data=request_data,partial=True)
                if serializer.is_valid():
                    serializer.save()
                
                    
                    response_={
                            "n": 1,
                            "msg": 'Schedule updated successfully',
                            "data":''                     
                        }
                    if encrypted_header == "1" :
                        data_to_serialize = convert_decimals_to_float(response_)
                        encdata = encrypt_data(json.dumps(data_to_serialize))
                        return Response(encdata,status=200)
                    else:
                        return Response(response_,status=200)
                else:
                    first_key, first_value = next(iter(serializer.errors.items()))
                    response_={
                                "n": 0,
                                "msg": first_key+' : '+ first_value[0],
                                "data":serializer.errors                    
                            }
                    if encrypted_header == "1" :
                        data_to_serialize = convert_decimals_to_float(response_)
                        encdata = encrypt_data(json.dumps(data_to_serialize))
                        return Response(encdata,status=200)
                    else:
                        return Response(response_,status=200)
                
            else:
                response_={
                            "n": 0,
                            "msg": 'schedule not found',
                            "data":[]                     
                        }
                if encrypted_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
                
                
        else:
            response_={
                        "n": 0,
                        "msg": msg,
                        "data":[]                     
                    }
            if encrypted_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)


class DeleteSchedule(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def post(self,request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        
        msg=''
        validation_status=True
        data=request_data.copy()

        schedule_id=request_data.get('schedule_id')
        if schedule_id is None or schedule_id =='':
            msg="Please provide schedule id"
            validation_status=False 
        

            
               
        if validation_status:
            schedule_obj=Schedule.objects.filter(id=schedule_id,isActive=True).first()
            if schedule_obj is not None:
                
                data['isActive']=False
                serializer=ScheduleSerializer(schedule_obj,data=data,partial=True)
                if serializer.is_valid():
                    serializer.save()
                
                    
                    response_={
                            "n": 1,
                            "msg": 'Schedule deleted successfully',
                            "data":''                     
                        }
                    if encrypted_header == "1" :
                        data_to_serialize = convert_decimals_to_float(response_)
                        encdata = encrypt_data(json.dumps(data_to_serialize))
                        return Response(encdata,status=200)
                    else:
                        return Response(response_,status=200)
                else:
                    first_key, first_value = next(iter(serializer.errors.items()))
                    response_={
                                "n": 0,
                                "msg": first_key+' : '+ first_value[0],
                                "data":serializer.errors                    
                            }
                    if encrypted_header == "1" :
                        data_to_serialize = convert_decimals_to_float(response_)
                        encdata = encrypt_data(json.dumps(data_to_serialize))
                        return Response(encdata,status=200)
                    else:
                        return Response(response_,status=200)
                
            else:
                response_={
                            "n": 0,
                            "msg": 'schedule not found',
                            "data":[]                     
                        }
                if encrypted_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
                
                
        else:
            response_={
                        "n": 0,
                        "msg": msg,
                        "data":[]                     
                    }
            if encrypted_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)


class GetScheduleById(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def post(self,request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        msg=''
        validation_status=True
        data=request_data.copy()

        schedule_id=request_data.get('schedule_id')
        if schedule_id is None or schedule_id =='':
            msg="Please provide schedule id"
            validation_status=False 

               
        if validation_status:
            schedule_obj=Schedule.objects.filter(id=schedule_id,isActive=True).first()
            if schedule_obj is not None:
                
                serializer=ScheduleSerializer(schedule_obj)
  
                response_={
                        "n": 1,
                        "msg": 'Schedule found successfully',
                        "data":serializer.data                     
                    }
                if encrypted_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
                
            else:
                response_={
                            "n": 0,
                            "msg": 'schedule not found',
                            "data":[]                     
                        }
                if encrypted_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
                
                
        else:
            response_={
                        "n": 0,
                        "msg": msg,
                        "data":[]                     
                    }
            if encrypted_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)


class ScheduleFilterApi(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    pagination_class = CustomPagination

    def post(self,request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        userid = request.user.id
        adminobj = UserAdmin.objects.filter(id=userid,isActive=True).first()
        
        member_type = adminobj.user_type
        if adminobj.member_of is None :
            member_of = str(adminobj.id)
        else:
            member_of = str(adminobj.member_of)
        
        schedule_objs=Schedule.objects.filter(college_ids=member_of,isActive=True).exclude(action_status='Decline')
        course_id=request_data.get('course')
        if course_id is not None and course_id !='':
            schedule_objs=schedule_objs.filter(course_ids__in=[course_id]) 
        # Apply non-empty filters
        filters = {
            'course_ids__in': [request_data.get('course')] if request_data.get('course') else None,
            'college_ids__in': [request_data.get('colleges')] if request_data.get('colleges') else None,
            'branch_id': request_data.get('branch_id'),
            'faculty_id': request_data.get('faculty_id'),
        }

        for key, value in filters.items():
            if value:
                schedule_objs = schedule_objs.filter(**{key: value})
        
        
        college_id=request_data.get('colleges')
        if college_id is not None and college_id !='':
            schedule_objs=schedule_objs.filter(college_ids__in=[college_id]) 
        
        
        branch_id=request_data.get('branch_id')
        if branch_id is not None and branch_id !='':
            schedule_objs=schedule_objs.filter(branch_id=branch_id) 
        
        faculty_id=request_data.get('faculty_id')
        if faculty_id is not None and faculty_id !='':
            schedule_objs=schedule_objs.filter(faculty_id=faculty_id) 

        start_date=request_data.get('startdate')
        if start_date is not None and start_date !='':
            schedule_objs=schedule_objs.filter(Q(start_date__gte=start_date)|Q(end_date__gte=start_date)) 
        
        end_date=request_data.get('enddate')
        if end_date is not None and end_date !='':
            schedule_objs=schedule_objs.filter(Q(end_date__lte=end_date)|Q(start_date__lte=end_date)) 

        status=request_data.get('status')
        if status is not None and status !='':
            now = datetime.now().time()  # Get the current time

            for schedule in schedule_objs:
                # Parse the start and end times from the schedule
                start_time = datetime.strptime(schedule.start_time, "%H:%M").time() if schedule.start_time else None
                end_time = datetime.strptime(schedule.end_time, "%H:%M").time() if schedule.end_time else None

                if status == "Upcoming":
                    # Check if the current time is before the start time
                    if start_time and now < start_time:
                        schedule_objs = schedule_objs.filter(id=schedule.id)

                elif status == "Ongoing":
                    # Check if the current time is between start and end times
                    if start_time and end_time and start_time <= now <= end_time:
                        schedule_objs = schedule_objs.filter(id=schedule.id)

                elif status == "Completed":
                    # Check if the current time is after the end time
                    if end_time and now > end_time:
                        schedule_objs = schedule_objs.filter(id=schedule.id)


        if schedule_objs.exists():
            page4 = self.paginate_queryset(schedule_objs)

            serializer=CustomScheduleSerializer(page4,many=True)

            response_={
                    "n": 1,
                    "msg": 'Schedule found successfully',
                    "data":serializer.data                     
                }

            if encrypted_header == "1" :
                paigna=self.get_paginated_response(serializer.data)
                data_to_serialize = convert_decimals_to_float(paigna)
                encdata = encrypt_data(json.dumps(data_to_serialize))

                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        else:
            response_={
                        "n": 0,
                        "msg": 'schedule not found',
                        "data":[]                     
                    }
            if encrypted_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
    



class ScheduleCalenderEvents(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encrypted_header = request.headers.get("encrypted", "")
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        

        schedule_objs = Schedule.objects.filter(isActive=True,college_ids__in=[str(request.user.id)])

        start_date=request_data.get('startdate')
        if start_date is not None and start_date !='':
            # schedule_objs=schedule_objs.filter(Q(start_date__gte=start_date)|Q(end_date__gte=start_date)) 
            schedule_objs=schedule_objs.filter(Q(start_date__gte=start_date)|Q(end_date__gte=start_date)) 
        
        end_date=request_data.get('enddate')
        if end_date is not None and end_date !='':
            schedule_objs=schedule_objs.filter(Q(end_date__lte=end_date)|Q(start_date__lte=end_date)) 








        if schedule_objs.exists():
            # Serialize schedules and format for calendar
            events = []
            for schedule in schedule_objs:
                serializer=CustomScheduleSerializer(schedule)

                dates_range = get_dates_from_range(serializer.data['start_date'], serializer.data['end_date'])
                for date_str in dates_range:
                    start_dt = datetime.strptime(f"{date_str}", "%Y-%m-%d")
                    end_dt = datetime.strptime(f"{date_str}", "%Y-%m-%d")
                    
                    # Corrected time comparison - add day only when start_time > end_time
                    if schedule.start_time > schedule.end_time:
                        end_dt += timedelta(days=1)
                    
                    event = {
                        "id": schedule.id,
                        "title": f"{serializer.data['schedulename']}  - {', '.join(serializer.data['college_names'])} - {', '.join(serializer.data['course_names'])} - {serializer.data['faculty_name']}",
                        "start": str(start_dt).split(' ')[0],  # Using isoformat for standard datetime string
                        "end": str(end_dt).split(' ')[0],
                        "allDay": not (schedule.start_time and schedule.end_time),  # Simplified allDay logic
                        "startTime": schedule.start_time,
                        "endTime": schedule.end_time,
                        "status": self.get_schedule_status(schedule),
                        "maxCapacity": schedule.max_capacity,
                        "date": date_str  # Adding original date for reference
                    }
                    events.append(event)

            response_ = {
                "n": len(events),
                "msg": "Schedule events fetched successfully",
                "data": events,
            }

            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            else:
                return Response(response_, status=200)
        else:
            response_ = {
                "n": 0,
                "msg": "No schedule events found",
                "data": [],
            }
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            else:
                return Response(response_, status=200)

    def get_schedule_status(self, schedule):
        now = datetime.now()
        if schedule.start_date and schedule.end_date:
            if schedule.start_date > now.date():
                return "Upcoming"
            elif schedule.end_date < now.date():
                return "Completed"
            elif schedule.start_date <= now.date() <= schedule.end_date:
                if schedule.start_time and schedule.end_time:
                    try:
                        start_time = datetime.strptime(schedule.start_time, "%H:%M").time()
                        end_time = datetime.strptime(schedule.end_time, "%H:%M").time()
                        if start_time <= now.time() <= end_time:
                            return "Ongoing"
                        elif now.time() < start_time:
                            return "Upcoming"
                        else:
                            return "Completed"
                    except ValueError:
                        return "Invalid Time Format"
                return "Ongoing"
        return "No Schedule"


class FilterFacultySchedulePendingRequestsListApi(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    pagination_class = CustomPagination

    def post(self,request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        
        schedule_objs=Schedule.objects.filter(isActive=True,faculty_id=str(request.user.id),action_status='Pending')
        course_id=request_data.get('course')
        if course_id is not None and course_id !='':
            schedule_objs=schedule_objs.filter(course_ids__in=[course_id]) 
        # Apply non-empty filters
        filters = {
            'course_ids__in': [request_data.get('course')] if request_data.get('course') else None,
            'college_ids__in': [request_data.get('colleges')] if request_data.get('colleges') else None,
            # 'branch_id': request_data.get('branch_id'),
            # 'faculty_id': request_data.get('faculty_id'),
        }

        for key, value in filters.items():
            if value:
                schedule_objs = schedule_objs.filter(**{key: value})
        
        
        college_id=request_data.get('colleges')
        if college_id is not None and college_id !='':
            schedule_objs=schedule_objs.filter(college_ids__in=[college_id]) 
        
        

        start_date=request_data.get('startdate')
        if start_date is not None and start_date !='':
            schedule_objs=schedule_objs.filter(Q(start_date__gte=start_date)|Q(end_date__gte=start_date)) 
        
        end_date=request_data.get('enddate')
        if end_date is not None and end_date !='':
            schedule_objs=schedule_objs.filter(Q(end_date__lte=end_date)|Q(start_date__lte=end_date)) 




        # status=request_data.get('status')
        # if status is not None and status !='':
        #     now = datetime.now().time()  # Get the current time

        #     for schedule in schedule_objs:
        #         # Parse the start and end times from the schedule
        #         start_time = datetime.strptime(schedule.start_time, "%H:%M").time() if schedule.start_time else None
        #         end_time = datetime.strptime(schedule.end_time, "%H:%M").time() if schedule.end_time else None

        #         if status == "Upcoming":
        #             # Check if the current time is before the start time
        #             if start_time and now < start_time:
        #                 schedule_objs = schedule_objs.filter(id=schedule.id)

        #         elif status == "Ongoing":
        #             # Check if the current time is between start and end times
        #             if start_time and end_time and start_time <= now <= end_time:
        #                 schedule_objs = schedule_objs.filter(id=schedule.id)

        #         elif status == "Completed":
        #             # Check if the current time is after the end time
        #             if end_time and now > end_time:
        #                 schedule_objs = schedule_objs.filter(id=schedule.id)


        if schedule_objs.exists():
            page4 = self.paginate_queryset(schedule_objs)

            serializer=CustomScheduleSerializer(page4,many=True)
            
            response_={
                    "n": 1,
                    "msg": 'Schedule found successfully',
                    "data":serializer.data                     
                }

            if encrypted_header == "1" :
                paigna=self.get_paginated_response(serializer.data)
                data_to_serialize = convert_decimals_to_float(paigna)
                encdata = encrypt_data(json.dumps(data_to_serialize))

                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        else:
            response_={
                        "n": 0,
                        "msg": 'schedule not found',
                        "data":[]                     
                    }
            if encrypted_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
    

class FilterFacultyScheduleApprovedRequestsListApi(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    pagination_class = CustomPagination

    def post(self,request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        
        schedule_objs=Schedule.objects.filter(isActive=True,faculty_id=str(request.user.id),action_status='Approved')
        course_id=request_data.get('course')
        if course_id is not None and course_id !='':
            schedule_objs=schedule_objs.filter(course_ids__in=[course_id]) 
        # Apply non-empty filters
        filters = {
            'course_ids__in': [request_data.get('course')] if request_data.get('course') else None,
            'college_ids__in': [request_data.get('colleges')] if request_data.get('colleges') else None,
            # 'branch_id': request_data.get('branch_id'),
            # 'faculty_id': request_data.get('faculty_id'),
        }

        for key, value in filters.items():
            if value:
                schedule_objs = schedule_objs.filter(**{key: value})
        
        
        college_id=request_data.get('colleges')
        if college_id is not None and college_id !='':
            schedule_objs=schedule_objs.filter(college_ids__in=[college_id]) 
        
        

        start_date=request_data.get('startdate')
        if start_date is not None and start_date !='':
            schedule_objs=schedule_objs.filter(Q(start_date__gte=start_date)|Q(end_date__gte=start_date)) 
        
        end_date=request_data.get('enddate')
        if end_date is not None and end_date !='':
            schedule_objs=schedule_objs.filter(Q(end_date__lte=end_date)|Q(start_date__lte=end_date)) 




        # status=request_data.get('status')
        # if status is not None and status !='':
        #     now = datetime.now().time()  # Get the current time

        #     for schedule in schedule_objs:
        #         # Parse the start and end times from the schedule
        #         start_time = datetime.strptime(schedule.start_time, "%H:%M").time() if schedule.start_time else None
        #         end_time = datetime.strptime(schedule.end_time, "%H:%M").time() if schedule.end_time else None

        #         if status == "Upcoming":
        #             # Check if the current time is before the start time
        #             if start_time and now < start_time:
        #                 schedule_objs = schedule_objs.filter(id=schedule.id)

        #         elif status == "Ongoing":
        #             # Check if the current time is between start and end times
        #             if start_time and end_time and start_time <= now <= end_time:
        #                 schedule_objs = schedule_objs.filter(id=schedule.id)

        #         elif status == "Completed":
        #             # Check if the current time is after the end time
        #             if end_time and now > end_time:
        #                 schedule_objs = schedule_objs.filter(id=schedule.id)


        if schedule_objs.exists():
            page4 = self.paginate_queryset(schedule_objs)

            serializer=CustomScheduleSerializer(page4,many=True)

            response_={
                    "n": 1,
                    "msg": 'Schedule found successfully',
                    "data":serializer.data                     
                }

            if encrypted_header == "1" :
                paigna=self.get_paginated_response(serializer.data)
                data_to_serialize = convert_decimals_to_float(paigna)
                encdata = encrypt_data(json.dumps(data_to_serialize))

                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        else:
            response_={
                        "n": 0,
                        "msg": 'schedule not found',
                        "data":[]                     
                    }
            if encrypted_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
    

class FilterFacultyScheduleDeclineRequestsListApi(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    pagination_class = CustomPagination

    def post(self,request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        
        schedule_objs=Schedule.objects.filter(isActive=True,faculty_id=str(request.user.id),action_status='Decline')
        course_id=request_data.get('course')
        if course_id is not None and course_id !='':
            schedule_objs=schedule_objs.filter(course_ids__in=[course_id]) 
        # Apply non-empty filters


        filters = {
            'course_ids__in': [request_data.get('course')] if request_data.get('course') else None,
            'college_ids__in': [request_data.get('colleges')] if request_data.get('colleges') else None,
            # 'branch_id': request_data.get('branch_id'),
            # 'faculty_id': request_data.get('faculty_id'),
        }

        for key, value in filters.items():
            if value:
                schedule_objs = schedule_objs.filter(**{key: value})
        

        college_id=request_data.get('colleges')
        if college_id is not None and college_id !='':
            schedule_objs=schedule_objs.filter(college_ids__in=[college_id]) 
        
        

        start_date=request_data.get('startdate')
        if start_date is not None and start_date !='':
            schedule_objs=schedule_objs.filter(Q(start_date__gte=start_date)|Q(end_date__gte=start_date)) 
        
        end_date=request_data.get('enddate')
        if end_date is not None and end_date !='':
            schedule_objs=schedule_objs.filter(Q(end_date__lte=end_date)|Q(start_date__lte=end_date)) 





        if schedule_objs.exists():
            page4 = self.paginate_queryset(schedule_objs)

            serializer=CustomScheduleSerializer(page4,many=True)

            response_={
                    "n": 1,
                    "msg": 'Schedule found successfully',
                    "data":serializer.data                     
                }

            if encrypted_header == "1" :
                paigna=self.get_paginated_response(serializer.data)
                data_to_serialize = convert_decimals_to_float(paigna)
                encdata = encrypt_data(json.dumps(data_to_serialize))

                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        else:
            response_={
                        "n": 0,
                        "msg": 'schedule not found',
                        "data":[]                     
                    }
            if encrypted_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
    

class ApproveScheduleRequest(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def post(self,request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        
        msg=''
        validation_status=True
        data=request_data.copy()

        schedule_id=request_data.get('schedule_id')
        if schedule_id is None or schedule_id =='':
            msg="Please provide schedule id"
            validation_status=False 
        

            
               
        if validation_status:
            schedule_obj=Schedule.objects.filter(id=schedule_id,isActive=True).first()
            if schedule_obj is not None:
                
                data['action_status']='Approved'
                serializer=ScheduleSerializer(schedule_obj,data=data,partial=True)
                if serializer.is_valid():
                    serializer.save()
                
                    
                    response_={
                            "n": 1,
                            "msg": 'Schedule approved successfully',
                            "data":''                     
                        }
                    if encrypted_header == "1" :
                        data_to_serialize = convert_decimals_to_float(response_)
                        encdata = encrypt_data(json.dumps(data_to_serialize))
                        return Response(encdata,status=200)
                    else:
                        return Response(response_,status=200)
                else:
                    first_key, first_value = next(iter(serializer.errors.items()))
                    response_={
                                "n": 0,
                                "msg": first_key+' : '+ first_value[0],
                                "data":serializer.errors                    
                            }
                    if encrypted_header == "1" :
                        data_to_serialize = convert_decimals_to_float(response_)
                        encdata = encrypt_data(json.dumps(data_to_serialize))
                        return Response(encdata,status=200)
                    else:
                        return Response(response_,status=200)
                
            else:
                response_={
                            "n": 0,
                            "msg": 'schedule not found',
                            "data":[]                     
                        }
                if encrypted_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
                
                
        else:
            response_={
                        "n": 0,
                        "msg": msg,
                        "data":[]                     
                    }
            if encrypted_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)



class DeclineScheduleRequest(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def post(self,request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        
        msg=''
        validation_status=True
        data=request_data.copy()

        schedule_id=request_data.get('schedule_id')
        if schedule_id is None or schedule_id =='':
            msg="Please provide schedule id"
            validation_status=False 
        decline_reason=request_data.get('decline_reason')
        if decline_reason is None or decline_reason =='':
            msg="Please provide schedule decline reason"
            validation_status=False 

               
        if validation_status:
            schedule_obj=Schedule.objects.filter(id=schedule_id,isActive=True).first()
            if schedule_obj is not None:
                data['action_status']='Decline'
                data['decline_reason']=data['decline_reason']
                serializer=ScheduleSerializer(schedule_obj,data=data,partial=True)
                if serializer.is_valid():
                    serializer.save()
                
                    
                    response_={
                            "n": 1,
                            "msg": 'Schedule decline successfully',
                            "data":''                     
                        }
                    if encrypted_header == "1" :
                        data_to_serialize = convert_decimals_to_float(response_)
                        encdata = encrypt_data(json.dumps(data_to_serialize))
                        return Response(encdata,status=200)
                    else:
                        return Response(response_,status=200)
                else:
                    first_key, first_value = next(iter(serializer.errors.items()))
                    response_={
                                "n": 0,
                                "msg": first_key+' : '+ first_value[0],
                                "data":serializer.errors                    
                            }
                    if encrypted_header == "1" :
                        data_to_serialize = convert_decimals_to_float(response_)
                        encdata = encrypt_data(json.dumps(data_to_serialize))
                        return Response(encdata,status=200)
                    else:
                        return Response(response_,status=200)
                
            else:
                response_={
                            "n": 0,
                            "msg": 'schedule not found',
                            "data":[]                     
                        }
                if encrypted_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
                
                
        else:
            response_={
                        "n": 0,
                        "msg": msg,
                        "data":[]                     
                    }
            if encrypted_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)



class RescheduleRequest(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def post(self,request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        
        msg=''
        validation_status=True
        data=request_data.copy()

        schedule_id=request_data.get('schedule_id')
        if schedule_id is None or schedule_id =='':
            msg="Please provide schedule id"
            validation_status=False 

        new_start_date=request_data.get('new_start_date')
        if new_start_date is None or new_start_date =='':
            msg="Please provide schedule new start date"
            validation_status=False 

        new_end_date=request_data.get('new_end_date')
        if new_end_date is None or new_end_date =='':
            msg="Please provide schedule new end date"
            validation_status=False 

        reschedule_reason=request_data.get('reschedule_reason')
        if reschedule_reason is None or reschedule_reason =='':
            msg="Please provide reschedule reason"
            validation_status=False 



               
        if validation_status:
            schedule_obj=Schedule.objects.filter(id=schedule_id,isActive=True).first()
            old_start_date=schedule_obj.start_date
            old_end_date=schedule_obj.end_date
            if schedule_obj is not None:
                data['action_status']='Approved'
                data['start_date']=new_start_date
                data['end_date']=new_end_date
                serializer=ScheduleSerializer(schedule_obj,data=data,partial=True)
                if serializer.is_valid():
                    serializer.save()
                    RescheduleLog.objects.create(
                        schedule_id=serializer.data['id'],
                        old_start_date=old_start_date,
                        old_end_date=old_end_date,
                        old_start_time=serializer.data['start_time'],
                        old_end_time=serializer.data['end_time'],
                        new_start_date=new_start_date,
                        new_end_date=new_end_date,
                        new_start_time=serializer.data['start_time'],
                        new_end_time=serializer.data['end_time'],
                        reschedule_reason=reschedule_reason,
                        )
                    
                    response_={
                            "n": 1,
                            "msg": 'Schedule reschedule successfully',
                            "data":''                     
                        }
                    if encrypted_header == "1" :
                        data_to_serialize = convert_decimals_to_float(response_)
                        encdata = encrypt_data(json.dumps(data_to_serialize))
                        return Response(encdata,status=200)
                    else:
                        return Response(response_,status=200)
                else:
                    first_key, first_value = next(iter(serializer.errors.items()))
                    response_={
                                "n": 0,
                                "msg": first_key+' : '+ first_value[0],
                                "data":serializer.errors                    
                            }
                    if encrypted_header == "1" :
                        data_to_serialize = convert_decimals_to_float(response_)
                        encdata = encrypt_data(json.dumps(data_to_serialize))
                        return Response(encdata,status=200)
                    else:
                        return Response(response_,status=200)
                
            else:
                response_={
                            "n": 0,
                            "msg": 'schedule not found',
                            "data":[]                     
                        }
                if encrypted_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
                
                
        else:
            response_={
                        "n": 0,
                        "msg": msg,
                        "data":[]                     
                    }
            if encrypted_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)



class FacultyCurrentScheduleFilterApi(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    pagination_class = CustomPagination
    def expand_schedule_objects(self, schedule_objs):
        """Expand schedule objects to unique college_id and course_id combinations"""
        expanded_schedules = []

        for schedule in schedule_objs:
            branch = Branch.objects.filter(id=schedule.branch_id, isActive=True).values('name').first()
            branch_name = branch['name'] if branch else None  # Extract name safely

            for college in schedule.college_ids.all():
                for course in schedule.course_ids.all():
                    start_time = (
                        datetime.strptime(schedule.start_time, "%H:%M").strftime("%I:%M %p")
                        if schedule.start_time else "N/A"
                    )
                    end_time = (
                        datetime.strptime(schedule.end_time, "%H:%M").strftime("%I:%M %p")
                        if schedule.end_time else "N/A"
                    )

                    expanded_schedules.append({
                        "id": schedule.id,
                        "schedulename": schedule.schedulename,
                        "college_id": college.id,
                        "college_name": college.name,
                        "course_id": course.id,
                        "course_name": course.course_name,
                        "mode": schedule.mode,
                        "formatted_start_date": schedule.start_date.strftime("%d %B, %Y") if schedule.start_date else None,
                        "formatted_end_date": schedule.end_date.strftime("%d %B, %Y") if schedule.end_date else None,
                        "formatted_time": f"{start_time} - {end_time}",
                        "branch_name": branch_name,  # Fixed branch name retrieval
                    })

        return expanded_schedules


    def post(self,request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        
        schedule_objs=Schedule.objects.filter(isActive=True).exclude(action_status='Decline')
        course_id=request_data.get('course')
        if course_id is not None and course_id !='':
            schedule_objs=schedule_objs.filter(course_ids__in=[course_id]) 
        # Apply non-empty filters
        filters = {
            'course_ids__in': [request_data.get('course')] if request_data.get('course') else None,
            'college_ids__in': [request_data.get('colleges')] if request_data.get('colleges') else None,
            'branch_id': request_data.get('branch_id'),
            'faculty_id': request_data.get('faculty_id'),
        }

        for key, value in filters.items():
            if value:
                schedule_objs = schedule_objs.filter(**{key: value})
        
        
        college_id=request_data.get('colleges')
        if college_id is not None and college_id !='':
            schedule_objs=schedule_objs.filter(college_ids__in=[college_id]) 
        
        
        branch_id=request_data.get('branch_id')
        if branch_id is not None and branch_id !='':
            schedule_objs=schedule_objs.filter(branch_id=branch_id) 
        
        faculty_id=str(request.user.id)
        if faculty_id is not None and faculty_id !='':
            schedule_objs=schedule_objs.filter(faculty_id=faculty_id) 

        start_date=request_data.get('startdate')
        if start_date is not None and start_date !='':
            schedule_objs=schedule_objs.filter(Q(start_date__gte=start_date)|Q(end_date__gte=start_date)) 
        
        end_date=request_data.get('enddate')
        if end_date is not None and end_date !='':
            schedule_objs=schedule_objs.filter(Q(end_date__lte=end_date)|Q(start_date__lte=end_date)) 

        status='Ongoing'
        if status is not None and status !='':
            now = datetime.now().time()  # Get the current time
            schedule_objs = schedule_objs.filter(start_time__lte=now, end_time__gte=now)



        if schedule_objs.exists():
            expanded_schedule_objs = self.expand_schedule_objects(schedule_objs)
            page4 = self.paginate_queryset(expanded_schedule_objs)
            serializer=UniqueScheduleSerializer(page4,many=True)
            response_={
                    "n": 1,
                    "msg": 'Schedule found successfully',
                    "data":serializer.data                     
                }



            if encrypted_header == "1" :
                paigna=self.get_paginated_response(serializer.data)
                data_to_serialize = convert_decimals_to_float(paigna)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                paigna=self.get_paginated_response(serializer.data)

                return Response(paigna,status=200)
        else:
            response_={
                        "count":0,
                        "next":None,
                        "previous":None,
                        "n": 0,
                        "msg": 'schedule not found',
                        "data":[]                     
                    }
            if encrypted_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
   


class FacultyUpcomingScheduleFilterApi(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    pagination_class = CustomPagination
    def expand_schedule_objects(self, schedule_objs):
        """Expand schedule objects to unique college_id and course_id combinations"""
        expanded_schedules = []

        for schedule in schedule_objs:
            branch = Branch.objects.filter(id=schedule.branch_id, isActive=True).values('name').first()
            branch_name = branch['name'] if branch else None  # Extract name safely

            for college in schedule.college_ids.all():
                for course in schedule.course_ids.all():
                    start_time = (
                        datetime.strptime(schedule.start_time, "%H:%M").strftime("%I:%M %p")
                        if schedule.start_time else "N/A"
                    )
                    end_time = (
                        datetime.strptime(schedule.end_time, "%H:%M").strftime("%I:%M %p")
                        if schedule.end_time else "N/A"
                    )

                    expanded_schedules.append({
                        "id": schedule.id,
                        "schedulename": schedule.schedulename,
                        "college_id": college.id,
                        "college_name": college.name,
                        "course_id": course.id,
                        "course_name": course.course_name,
                        "mode": schedule.mode,
                        "formatted_start_date": schedule.start_date.strftime("%d %B, %Y") if schedule.start_date else None,
                        "formatted_end_date": schedule.end_date.strftime("%d %B, %Y") if schedule.end_date else None,
                        "formatted_time": f"{start_time} - {end_time}",
                        "branch_name": branch_name,  # Fixed branch name retrieval
                    })

        return expanded_schedules


    def post(self,request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')
        request_data, error_response = handle_request_body(request)
        
        if error_response:
            return error_response
        
        
        schedule_objs=Schedule.objects.filter(isActive=True).exclude(action_status='Decline')
        course_id=request_data.get('course')
        if course_id is not None and course_id !='':
            schedule_objs=schedule_objs.filter(course_ids__in=[course_id]) 
        # Apply non-empty filters
        filters = {
            'course_ids__in': [request_data.get('course')] if request_data.get('course') else None,
            'college_ids__in': [request_data.get('colleges')] if request_data.get('colleges') else None,
            'branch_id': request_data.get('branch_id'),
            'faculty_id': request_data.get('faculty_id'),
        }

        for key, value in filters.items():
            if value:
                schedule_objs = schedule_objs.filter(**{key: value})
        
        
        college_id=request_data.get('colleges')
        if college_id is not None and college_id !='':
            schedule_objs=schedule_objs.filter(college_ids__in=[college_id]) 
        
        
        branch_id=request_data.get('branch_id')
        if branch_id is not None and branch_id !='':
            schedule_objs=schedule_objs.filter(branch_id=branch_id) 
        
        faculty_id=request.user.id
        if faculty_id is not None and faculty_id !='':
            schedule_objs=schedule_objs.filter(faculty_id=faculty_id) 

        start_date=request_data.get('startdate')
        if start_date is not None and start_date !='':
            schedule_objs=schedule_objs.filter(Q(start_date__gte=start_date)|Q(end_date__gte=start_date)) 
        
        end_date=request_data.get('enddate')
        if end_date is not None and end_date !='':
            schedule_objs=schedule_objs.filter(Q(end_date__lte=end_date)|Q(start_date__lte=end_date)) 

        status='Upcoming'
        if status is not None and status !='':
            now = datetime.now().time()  # Get the current time
            schedule_objs = schedule_objs.filter(start_time__gte=now, end_time__gte=now)



        if schedule_objs.exists():
            expanded_schedule_objs = self.expand_schedule_objects(schedule_objs)
            page4 = self.paginate_queryset(expanded_schedule_objs)
            serializer=UniqueScheduleSerializer(page4,many=True)
            response_={
                    "count":0,
                    "next":None,
                    "previous":None,
                    "n": 1,
                    "msg": 'Schedule found successfully',
                    "data":serializer.data                     
                }

            if encrypted_header == "1" :
                paigna=self.get_paginated_response(serializer.data)
                data_to_serialize = convert_decimals_to_float(paigna)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        else:
            response_={
                        "count":0,
                        "next":None,
                        "previous":None,
                        "n": 0,
                        "msg": 'schedule not found',
                        "data":[]                     
                    }
            if encrypted_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
   


class FacultyPreviousScheduleFilterApi(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    pagination_class = CustomPagination
    def expand_schedule_objects(self, schedule_objs):
        """Expand schedule objects to unique college_id and course_id combinations"""
        expanded_schedules = []

        for schedule in schedule_objs:
            branch = Branch.objects.filter(id=schedule.branch_id, isActive=True).values('name').first()
            branch_name = branch['name'] if branch else None  # Extract name safely

            for college in schedule.college_ids.all():
                for course in schedule.course_ids.all():
                    start_time = (
                        datetime.strptime(schedule.start_time, "%H:%M").strftime("%I:%M %p")
                        if schedule.start_time else "N/A"
                    )
                    end_time = (
                        datetime.strptime(schedule.end_time, "%H:%M").strftime("%I:%M %p")
                        if schedule.end_time else "N/A"
                    )

                    expanded_schedules.append({
                        "id": schedule.id,
                        "schedulename": schedule.schedulename,
                        "college_id": college.id,
                        "college_name": college.name,
                        "course_id": course.id,
                        "course_name": course.course_name,
                        "mode": schedule.mode,
                        "formatted_start_date": schedule.start_date.strftime("%d %B, %Y") if schedule.start_date else None,
                        "formatted_end_date": schedule.end_date.strftime("%d %B, %Y") if schedule.end_date else None,
                        "formatted_time": f"{start_time} - {end_time}",
                        "branch_name": branch_name,  # Fixed branch name retrieval
                    })

        return expanded_schedules


    def post(self,request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')
        request_data, error_response = handle_request_body(request)
        
        if error_response:
            return error_response
        
        
        schedule_objs=Schedule.objects.filter(isActive=True).exclude(action_status='Decline')
        course_id=request_data.get('course')
        if course_id is not None and course_id !='':
            schedule_objs=schedule_objs.filter(course_ids__in=[course_id]) 
        # Apply non-empty filters
        filters = {
            'course_ids__in': [request_data.get('course')] if request_data.get('course') else None,
            'college_ids__in': [request_data.get('colleges')] if request_data.get('colleges') else None,
            'branch_id': request_data.get('branch_id'),
            'faculty_id': request_data.get('faculty_id'),
        }

        for key, value in filters.items():
            if value:
                schedule_objs = schedule_objs.filter(**{key: value})
        
        
        college_id=request_data.get('colleges')
        if college_id is not None and college_id !='':
            schedule_objs=schedule_objs.filter(college_ids__in=[college_id]) 
        
        
        branch_id=request_data.get('branch_id')
        if branch_id is not None and branch_id !='':
            schedule_objs=schedule_objs.filter(branch_id=branch_id) 
        
        faculty_id=request.user.id
        if faculty_id is not None and faculty_id !='':
            schedule_objs=schedule_objs.filter(faculty_id=faculty_id) 

        start_date=request_data.get('startdate')
        if start_date is not None and start_date !='':
            schedule_objs=schedule_objs.filter(Q(start_date__gte=start_date)|Q(end_date__gte=start_date)) 
        
        end_date=request_data.get('enddate')
        if end_date is not None and end_date !='':
            schedule_objs=schedule_objs.filter(Q(end_date__lte=end_date)|Q(start_date__lte=end_date)) 

        status='Completed'
        if status is not None and status !='':
            now = datetime.now().time()  # Get the current time
            schedule_objs = schedule_objs.filter(start_time__lte=now, end_time__lte=now)



        if schedule_objs.exists():
            expanded_schedule_objs = self.expand_schedule_objects(schedule_objs)
            page4 = self.paginate_queryset(expanded_schedule_objs)
            serializer=UniqueScheduleSerializer(page4,many=True)
            response_={
                    "count":0,
                    "next":None,
                    "previous":None,
                    "n": 1,
                    "msg": 'Schedule found successfully',
                    "data":serializer.data                     
                }

            if encrypted_header == "1" :
                paigna=self.get_paginated_response(serializer.data)
                data_to_serialize = convert_decimals_to_float(paigna)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        else:
            response_={
                        "count":0,
                        "next":None,
                        "previous":None,
                        "n": 0,
                        "msg": 'schedule not found',
                        "data":[]                     
                    }
            if encrypted_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
   

def format_time(time_str):
    try:
        # Try parsing as HH:MM:SS
        time_obj = datetime.strptime(time_str, "%H:%M:%S")
    except ValueError:
        try:
            # Try parsing as HH:MM
            time_obj = datetime.strptime(time_str, "%H:%M")
        except ValueError:
            try:
                # Try parsing as H:M:S (handling single-digit hours)
                time_obj = datetime.strptime(time_str, "%I:%M:%S")
            except ValueError:
                return "Invalid Time Format"
    
    return time_obj.strftime("%H:%M:%S")  #

class GetScheduleAttendance(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def post(self,request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        
        msg=''
        validation_status=True
        data=request_data.copy()

        schedule_id=request_data.get('schedule_id')
        if schedule_id is None or schedule_id =='':
            msg="Please provide schedule id"
            validation_status=False 

        schedule_date=request_data.get('schedule_date')
        if schedule_date is None or schedule_date =='':
            msg="Please provide schedule date"
            validation_status=False 

        course_id=request_data.get('course_id')
        # if course_id is None or course_id =='':
        #     msg="Please provide course id"
        #     validation_status=False 

        college_id=request_data.get('college_id')
        # if college_id is None or college_id =='':
            # msg="Please provide college id"
            # validation_status=False 
        faculty_id=str(request.user.id)


               
        if validation_status:
            schedule_obj=Schedule.objects.filter(id=schedule_id,isActive=True,)
            if course_id is not None and course_id !='':
                schedule_obj=schedule_obj.filter(course_ids=course_id,).first()
            else:
                schedule_obj=schedule_obj.first()

                

            if schedule_obj is not None:
                serializer=CustomScheduleSerializer(schedule_obj)
                new_serializer=serializer.data

                if course_id is None or course_id =='':
                    course_id=new_serializer['course_ids'][0]

                if college_id is None or college_id =='':
                    college_id=new_serializer['college_ids'][0]

                schedule_list_obj=Schedule.objects.filter(faculty_id=faculty_id,start_date__lte=schedule_date,end_date__gte=schedule_date,isActive=True).exclude(action_status="Decline")
                schedule_list_serializer=CustomScheduleSerializer(schedule_list_obj,many=True)
                

                candidate_ids=list(Enrollments.objects.filter(course=course_id,schedule=serializer.data['id'],isActive=True).order_by('candidate').distinct("candidate").values_list('candidate',flat=True))

                candidate_objs=Candidate.objects.filter(id__in=candidate_ids,isActive=True)
                candidate_serializer=CandidateSerializer(candidate_objs,many=True)
                schedule_attendance=[]
                for candidate in candidate_serializer.data:
                    candidate['candidate_name']=candidate['first_name']+' '+candidate['middle_name']+' '+candidate['last_name']

                    attendance_obj=CandidateAttendance.objects.filter(candidate_id=candidate['id'],schedule_id=serializer.data['id'],course_id=course_id,college_id=college_id,faculty_id=faculty_id,attendance_date=schedule_date).first()
                    candidate['checkin_time']=''
                    candidate['checkout_time']=''
                    candidate['absent']=False

                    if attendance_obj is not None:
                        candidate['checkin_time']=attendance_obj.checkin_time
                        candidate['checkout_time']=attendance_obj.checkout_time
                        candidate['absent']=attendance_obj.absent
                    

                    candidate['course_id']=course_id
                    candidate['college_id']=college_id

                    schedule_attendance.append(candidate)

                response_={
                        "n": 1,
                        "msg": 'Schedule attendance found successfully',
                        "data":{
                            "schedule":new_serializer,
                            "schedule_list":schedule_list_serializer.data,
                            "schedule_attendance":schedule_attendance
                        }                     
                    }
                if encrypted_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
               
                
            else:
                response_={
                            "n": 0,
                            "msg": 'schedule not found',
                            "data":{}                     
                        }
                if encrypted_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
                
                
        else:
            response_={
                        "n": 0,
                        "msg": msg,
                        "data":{}                    
                    }
            if encrypted_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)

class GetScheduleCandidatesAttendance(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def post(self,request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        
        msg=''
        validation_status=True
        data=request_data.copy()

        schedule_id=request_data.get('schedule_id')
        if schedule_id is None or schedule_id =='':
            msg="Please provide schedule id"
            validation_status=False 



        course_id=request_data.get('course_id')
        if course_id is None or course_id =='':
            msg="Please provide course id"
            validation_status=False 

        college_id=request_data.get('college_id')
        if college_id is None or college_id =='':
            msg="Please provide college id"
            validation_status=False 
        faculty_id=str(request.user.id)

               
        if validation_status:
            schedule_obj=Schedule.objects.filter(id=schedule_id,isActive=True,
                    # college_ids__in=[str(college_id)],course_ids__in=[course_id]
                                                 ).first()

            if schedule_obj is not None:
                serializer=CustomScheduleSerializer(schedule_obj)
                new_serializer=serializer.data
                new_serializer['total_days']=calculate_days_difference(new_serializer['start_date'],new_serializer['end_date'])
                candidate_ids=list(Enrollments.objects.filter(course=course_id,schedule=serializer.data['id'],isActive=True).order_by('candidate').distinct("candidate").values_list('candidate',flat=True))

                new_serializer['college_name']=''
                # college_obj = UserAdmin.objects.filter(id=str(college_id), isActive=True).values('name').first()
                # new_serializer['college_name'] = college_obj['name'] if college_obj else None  # Extract name safely

                course_obj = Course.objects.filter(id=course_id, isActive=True).values('course_name').first()
                new_serializer['course_name'] = course_obj['course_name'] if course_obj else None  # Extract name safely

                candidate_objs=Candidate.objects.filter(id__in=candidate_ids,isActive=True)
                candidate_serializer=CandidateSerializer(candidate_objs,many=True)
                schedule_attendance=[]

                sum_of_attendance=0

                for candidate in candidate_serializer.data:
                    candidate['candidate_name']=candidate['first_name']+' '+candidate['middle_name']+' '+candidate['last_name']
                    candidate['course_id']=course_id
                    candidate['college_id']=college_id
                    candidate['total_days']=new_serializer['total_days']
                    


                    candidate['country_name'] = ""
                    if candidate['country'] is not None and candidate['country'] != "":
                        country_object = Country.objects.filter(id=candidate['country']).first()
                        if country_object is not None:
                            candidate['country_name'] = country_object.name
  

                    candidate['state_name'] = ""

                    if candidate['state'] is not None and candidate['state'] != "":
                        state_object = State.objects.filter(id=candidate['state']).first()
                        if state_object is not None:
                            candidate['state_name'] = state_object.name
           






                    
                    candidate['present_count']=CandidateAttendance.objects.filter(candidate_id=candidate['id'],schedule_id=serializer.data['id'],course_id=course_id,college_id=college_id,faculty_id=faculty_id,attendance_date__gte=new_serializer['start_date'],attendance_date__lte=new_serializer['end_date']).exclude(absent=True).count()
                    sum_of_attendance+=int(candidate['present_count'])

                    schedule_attendance.append(candidate)
                new_serializer['Average_Class_Attendance']=round(int(sum_of_attendance)/int(new_serializer['total_days']))

                response_={
                        "n": 1,
                        "msg": 'Schedule attendance found successfully',
                        "data":{
                            "schedule":new_serializer,
                            "schedule_attendance":schedule_attendance
                        }                     
                    }
                if encrypted_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
               
                
            else:
                response_={
                            "n": 0,
                            "msg": 'schedule not found',
                            "data":{}                     
                        }
                if encrypted_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
                
                
        else:
            response_={
                        "n": 0,
                        "msg": msg,
                        "data":{}                    
                    }
            if encrypted_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)


class ClassListByCourse(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        return self._list_classes(request, request_data)

    def _list_classes(self, request, request_data):
        encrypted_header = ""

        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')

        course_id = request_data.get('course_id')

        if course_id is None or course_id == "":
            response_ = {
                "n": 0,
                "msg": "Course id is required.",
                "data": {}
            }
            return self._respond(response_, encrypted_header)

        course_obj = Course.objects.filter(
            id=course_id,
            isActive=True,og_code=str(request.user.og_code)
        ).first()

        if course_obj is None:
            response_ = {
                "n": 0,
                "msg": "Course not found.",
                "data": {}
            }
            return self._respond(response_, encrypted_header)

        mapped_class_ids = CourseClass.objects.filter(
            course_id=course_id,
            isActive=True,og_code=str(request.user.og_code)
        ).values_list('class_id', flat=True)

        if not mapped_class_ids:
            response_ = {
                "n": 1,
                "msg": "No classes found for the course.",
                "data": []
            }
            return self._respond(response_, encrypted_header)

        class_group_obj = ClassGroup.objects.filter(
            id__in=mapped_class_ids,
            isActive=True,og_code=str(request.user.og_code)
        )

        semester_id = request_data.get("semester_id")
        class_group_obj = class_group_obj.order_by("class_name", "division")
        if semester_id not in (None, ""):
            try:
                semester_id = str(int(semester_id))
            except (TypeError, ValueError):
                return self._respond({"n": 0, "msg": "Semester ID must be an integer.", "data": []}, encrypted_header)
            class_group_obj = [
                group for group in class_group_obj
                if semester_id in {str(value) for value in (group.semester_ids or [])}
            ]

        serializer = ClassGroupSerializer(
            class_group_obj,
            many=True
        )

        class_group_data = serializer.data
        semester_ids_all = set()
        for item in class_group_data:
            raw_ids = item.get('semester_ids') or []
            for sid in raw_ids:
                semester_ids_all.add(int(sid))

        semester_map = {
            obj.id: obj for obj in Semester.objects.filter(
                id__in=semester_ids_all, isActive=True
            )
        }

        for item in class_group_data:
            item['course_id'] = course_obj.id
            item['course_name'] = course_obj.course_name
            item['course_code'] = course_obj.course_code

            item['academic_year_id'] = None
            item['academic_year_name'] = ""

            item['department_id'] = None
            item['department_name'] = ""
            item['department_code'] = ""

            raw_ids = item.get('semester_ids') or []
            semester_items = []
            for sid in raw_ids:
                semester_obj = semester_map.get(int(sid))
                if semester_obj is not None:
                    semester_items.append({
                        'semester_id': semester_obj.id,
                        'semester_name': semester_obj.semester_name,
                        'semester_number': semester_obj.semester_number,
                    })
            item['semester_list'] = semester_items

        response_ = {
            "n": 1,
            "msg": "Classes found successfully.",
            "data": class_group_data
        }

        return self._respond(response_, encrypted_header)

    def _respond(self, response_, encrypted_header):
        if encrypted_header == "1":
            data_to_serialize = convert_decimals_to_float(
                response_
            )
            encdata = encrypt_data(
                json.dumps(data_to_serialize)
            )
            return Response(encdata, status=200)

        return Response(response_, status=200)


class TimetableTemplateListByYearSemester(GenericAPIView):
    """
    API endpoint to list timetable templates filtered by academic year and semester.
    
    POST /api/schedule/timetable-template-list/
    
    Request Body:
    {
        "academic_year_id": 1,  # Required
        "semester_id": 1        # Required
    }
    
    Response:
    {
        "n": 1,
        "msg": "Templates retrieved successfully",
        "data": [
            {
                "id": 1,
                "template_name": "Template 1",
                "class_name": "F.Y.B.Sc.",
                "total_lectures": 7,
                "created_by_name": "Mr. Satyavan M. Kunjir",
                "created_date": "09/08/2026"
            }
        ]
    }
    """
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    pagination_class = CustomPagination

    def post(self, request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        academic_year_id = request_data.get('academic_year_id')
        semester_id = request_data.get('semester_id') or request_data.get('semester_id')
        subject_id = request_data.get('subject_id')
        class_group_id = request_data.get('class_group_id')
        course_id = request_data.get('course_id')


        templates_queryset = TimetableTemplate.objects.filter(
                    isActive=True,og_code=str(request.user.og_code)
                ).order_by('-createdAt')

        
        if class_group_id is not None and class_group_id !='':
            templates_queryset=templates_queryset.filter(class_group_id=class_group_id)
        if course_id is not None and course_id !='':
            templates_queryset=templates_queryset.filter(course_id=course_id)
        if semester_id is not None and semester_id !='':
            templates_queryset=templates_queryset.filter(semester_id=semester_id)
        if academic_year_id is not None and academic_year_id !='':
            templates_queryset=templates_queryset.filter(academic_year_id=academic_year_id)


        if subject_id not in (None, ''):
            slot_template_ids = TimetableSlot.objects.filter(
                subject_id=subject_id,
                isActive=True,og_code=str(request.user.og_code)
            ).values_list('timetable_template_id', flat=True)
            templates_queryset = templates_queryset.filter(id__in=slot_template_ids)

        if templates_queryset.exists():
            page = self.paginate_queryset(templates_queryset)
            class_group_map = {
                cg.id: cg
                for cg in ClassGroup.objects.filter(
                    id__in={t.class_group_id for t in page},
                    isActive=True
                )
            }
            semester_ids_all = set()
            for cg in class_group_map.values():
                for sid in (cg.semester_ids or []):
                    semester_ids_all.add(int(sid))
            semester_map = {
                s.id: s
                for s in Semester.objects.filter(
                    id__in=semester_ids_all,
                    isActive=True
                )
            }
            creator_ids = {
                t.created_by or t.createdBy for t in page
                if (t.created_by or t.createdBy)
            }
            valid_creator_ids = set()
            for creator_id in creator_ids:
                try:
                    uuid.UUID(str(creator_id))
                except (AttributeError, TypeError, ValueError):
                    continue
                valid_creator_ids.add(str(creator_id))
            user_map = {
                str(u.id): u
                for u in UserAdmin.objects.filter(id__in=valid_creator_ids, isActive=True)
            }
            slot_count_map = {
                row['timetable_template_id']: row['total']
                for row in TimetableSlot.objects.filter(
                    timetable_template_id__in=[t.id for t in page],
                    isActive=True
                ).values('timetable_template_id').annotate(total=Count('id'))
            }

            serializer = TimetableTemplateListSerializer(
                page,
                many=True,
                context={
                    'class_group_map': class_group_map,
                    'semester_map': semester_map,
                    'user_map': user_map,
                    'slot_count_map': slot_count_map,
                }
            )

            response_ = {
                "n": 1,
                "msg": "Templates retrieved successfully",
                "data": serializer.data
            }

            if encrypted_header == "1":
                paginated_response = self.get_paginated_response(serializer.data)
                data_to_serialize = convert_decimals_to_float(paginated_response)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            else:
                return Response(self.get_paginated_response(serializer.data), status=200)
        else:
            response_ = {
                "n": 1,
                "msg": "No templates found",
                "data": []
            }
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            else:
                return Response(response_, status=200)


class TemplateSlotEdit(GenericAPIView):
    """
    API to edit a single lecture slot of a timetable template by template id, lecture day and lecture no.

    POST /api/schedule/template-edit/

    Request Body:
    {
        "template_id": 1,       # Required
        "lecture_day": 0,       # Required (0 = Monday)
        "lecture_no": 1,        # Required (period number)
        "start_time": "09:00 AM",
        "end_time": "10:00 AM",
        "course_id": 9,
        "faculty_id": "1",
        "room_number": "101",
        "entry_for": "lecture",
        "lecture_type": "THEORY"
    }

    Response:
    {
        "n": 1,
        "msg": "Template lecture updated successfully",
        "data": { ...updated slot... }
    }
    """
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    @transaction.atomic
    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        org = str(request.user.og_code)

        def respond(n, msg, data=None):
            result = {"n": n, "msg": msg, "data": data or []}
            if request.headers.get("encrypted") == "1":
                return Response(encrypt_data(json.dumps(result)))
            return Response(result)

        slots = TimetableSlot.objects.select_for_update().filter(isActive=True, og_code=org)
        try:
            if request_data.get("slot_id"):
                slot = slots.filter(pk=int(request_data["slot_id"])).first()
            else:
                slot = slots.filter(
                    timetable_template_id=int(request_data.get("template_id")),
                    day_of_week=int(request_data.get("lecture_day")),
                    period_number=int(request_data.get("lecture_no")),
                ).first()
        except (TypeError, ValueError, OverflowError):
            return respond(0, "Enter a valid timetable slot.")
        if slot is None:
            return respond(0, "Timetable slot not found.")
        if VisitingLecture.objects.filter(og_code=org, slot_id=slot.pk, isActive=True, status="APPROVED",
                                          lecture_date__gte=timezone.localdate()).exists():
            return respond(0, "Cancel the approved guest lecture before changing this slot.")

        template = TimetableTemplate.objects.filter(pk=slot.timetable_template_id, og_code=org, isActive=True).first()
        if template is None:
            return respond(0, "Timetable template not found.")

        start = slot.start_time if "start_time" not in request_data else request_data["start_time"]
        end = slot.end_time if "end_time" not in request_data else request_data["end_time"]
        start_clock = optional_period_time(start)
        end_clock = optional_period_time(end)
        if start_clock is None or end_clock is None or start_clock >= end_clock:
            return respond(0, "End time must be after start time.")

        subject = str(request_data.get("subject_id", slot.subject_id) or "").strip()
        faculty = str(request_data.get("faculty_id", slot.faculty_id) or "").strip()
        lecture_type = str(request_data.get("lecture_type") or slot.lecture_type or "THEORY").strip().upper()
        entry_for = str(request_data.get("entry_for") or slot.entry_for or "lecture").strip().lower()
        if "lecture_type" in request_data and "entry_for" not in request_data and lecture_type != slot.lecture_type:
            entry_for = {"THEORY": "lecture", "LAB": "practical"}.get(lecture_type, lecture_type.lower())
        room = str(request_data.get("room_number", slot.room_number) or "").strip()
        batch_id = request_data.get("batch_id", slot.batch_id)
        if lecture_type in ("PRACTICAL", "LAB") and faculty:
            try:
                batch_id = serializers.IntegerField(min_value=1, max_value=2**63 - 1).run_validation(batch_id)
            except serializers.ValidationError:
                return respond(0, "Select a practical batch.")
            if not PracticalBatch.objects.filter(
                pk=batch_id, og_code=org, isActive=True, academic_year_id=template.academic_year_id,
                course_id=template.course_id, class_id=template.class_group_id, semester_id=template.semester_id,
            ).exists():
                return respond(0, "Select a batch from this academic year, course, class, and semester.")
        else:
            batch_id = None
        if len(room) > 50 or len(lecture_type) > 30 or len(entry_for) > 50:
            return respond(0, "Room and lecture labels must fit the timetable fields.")
        if subject and (not subject.isascii() or not subject.isdigit() or len(subject) > 18):
            return respond(0, "Select a valid subject.")
        if subject:
            subject_type = Subject.objects.filter(pk=int(subject), og_code=org, isActive=True).values_list("subject_type", flat=True).first()
            if subject_type is None:
                return respond(0, "Subject not found.")
            allowed_types = {
                "THEORY": {"THEORY", "THEORY_PRACTICAL"},
                "PRACTICAL": {"PRACTICAL", "LAB", "THEORY_PRACTICAL"},
                "LAB": {"PRACTICAL", "LAB", "THEORY_PRACTICAL"},
            }.get(lecture_type, {lecture_type})
            if (subject != (slot.subject_id or "") or lecture_type != slot.lecture_type) and subject_type not in allowed_types:
                return respond(0, "Select a subject that matches the lecture type.")
        if faculty and not subject:
            return respond(0, "Select a subject before assigning faculty.")
        if faculty:
            try:
                faculty = str(uuid.UUID(faculty))
            except ValueError:
                return respond(0, "Select a valid faculty member.")
            assigned = FacultyCourseAllocation.objects.filter(
                Q(semester_id=template.semester_id) | Q(semester_id__isnull=True),
                Q(class_id=template.class_group_id) | Q(class_id__isnull=True),
                faculty_id=faculty, academic_year_id=template.academic_year_id, course_id=template.course_id,
                subject_id=int(subject), isActive=True, og_code=org,
            ).exists()
            if not assigned:
                return respond(0, "Allocate this subject to the faculty member before assigning the slot.")
            member = UserAdmin.objects.select_for_update().filter(pk=faculty, og_code=org, role=5, isActive=True, deactivate=False).first()
            if member is None:
                return respond(0, "Active faculty member not found.")
            if faculty_has_slot_conflict(template, slot, faculty, start_clock, end_clock):
                return respond(0, "This faculty member already has an overlapping timetable slot.")

        current = set(slot.additional_teachers.values_list("faculty_id", flat=True))
        raw = request_data.get("additional_faculty_ids", list(current) if batch_id else [])
        if not isinstance(raw, list) or len(raw) > 100 or (raw and (not batch_id or not faculty)):
            return respond(0, "Choose a batch and lead teacher before adding teachers.")
        try:
            team = {str(uuid.UUID(str(key))) for key in raw}
        except ValueError:
            return respond(0, "Invalid batch teacher.")
        team.discard(faculty)
        if team:
            allocated = FacultyCourseAllocation.objects.filter(
                academic_year_id=template.academic_year_id, course_id=template.course_id,
                semester_id=template.semester_id, class_id=template.class_group_id, isActive=True,
                og_code=org, faculty_id__in=team,
            ).values_list("faculty_id", flat=True)
            active = UserAdmin.objects.select_for_update().filter(
                pk__in=team, role=5, og_code=org, isActive=True, deactivate=False,
            ).order_by("id")
            if team != {str(member.pk) for member in active} or team != set(allocated):
                return respond(0, "Choose active teachers assigned to this class and semester.")
            if any(faculty_has_slot_conflict(template, slot, key, start_clock, end_clock) for key in team):
                return respond(0, "A selected batch teacher has an overlapping lecture.")
        saved = LectureEntry.objects.filter(timetable_slot_id=slot.id, isActive=True, og_code=org).exists()
        if saved and (
            subject != (slot.subject_id or "") or faculty != (slot.faculty_id or "")
            or start_clock != optional_period_time(slot.start_time) or end_clock != optional_period_time(slot.end_time)
            or lecture_type != slot.lecture_type.upper() or entry_for != str(slot.entry_for or "lecture").lower()
            or batch_id != slot.batch_id or current != team
        ):
            return respond(0, "Lectures have been recorded for this slot, so its scheduling and batch details are locked.")

        slot.start_time = start_clock.strftime("%H:%M")
        slot.end_time = end_clock.strftime("%H:%M")
        slot.subject_id, slot.faculty_id = subject or None, faculty
        slot.room_number, slot.entry_for, slot.lecture_type = room, entry_for, lecture_type
        slot.batch_id = batch_id
        slot.updatedAt = timezone.now()
        slot.updatedBy = str(request.user.id)
        slot.save()
        if current != team:
            slot.additional_teachers.all().delete()
            BatchTeacher.objects.bulk_create([BatchTeacher(slot=slot, faculty_id=key) for key in team])
        return respond(1, "Template lecture updated successfully", {
            **TimetableSlotSerializer(slot).data,
            "template_id": template.id, "lecture_day": slot.day_of_week, "lecture_no": slot.period_number,
        })


def faculty_has_slot_conflict(template, slot, faculty_id, start, end):
    overlapping_templates = TimetableTemplate.objects.filter(isActive=True, og_code=template.og_code)
    if template.effective_from:
        overlapping_templates = overlapping_templates.filter(Q(effective_to__isnull=True) | Q(effective_to__gte=template.effective_from))
    if template.effective_to:
        overlapping_templates = overlapping_templates.filter(Q(effective_from__isnull=True) | Q(effective_from__lte=template.effective_to))

    existing_slots = TimetableSlot.objects.filter(
        timetable_template_id__in=overlapping_templates.values("id"), day_of_week=slot.day_of_week,
        isActive=True, og_code=template.og_code,
    ).filter(teacher_filter(faculty_id)).exclude(pk=slot.pk)
    for other_start, other_end in existing_slots.values_list("start_time", "end_time"):
        other_start, other_end = optional_period_time(other_start), optional_period_time(other_end)
        if other_start and other_end and other_start < end and start < other_end:
            return True
    return False


class TemplateSlotDetails(GenericAPIView):

    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        slot_id = request_data.get('slot_id')
        slot_obj = TimetableSlot.objects.filter(
            id=slot_id,isActive=True,og_code=str(request.user.og_code)
        ).first()

        if slot_obj is None:
            response_ = {
                "n": 0,
                "msg": "Lecture not found for this template",
                "data": []
            }
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            else:
                return Response(response_, status=200)


        response_ = {
            "n": 1,
            "msg": "Template lecture updated successfully",
            "data": {
                "id": slot_obj.id,
                "template_id": slot_obj.timetable_template_id,
                "lecture_day": slot_obj.day_of_week,
                "lecture_no": slot_obj.period_number,
                "start_time": slot_obj.start_time,
                "end_time": slot_obj.end_time,
                "subject_id": slot_obj.subject_id,
                "faculty_id": slot_obj.faculty_id,
                "room_number": slot_obj.room_number,
                "entry_for": slot_obj.entry_for,
                "lecture_type": slot_obj.lecture_type,
                "batch_id": slot_obj.batch_id,
                "additional_faculty_ids": list(slot_obj.additional_teachers.values_list("faculty_id", flat=True)),
            }
        }

        if encrypted_header == "1":
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata, status=200)
        else:
            return Response(response_, status=200)



class SemesterListByCourse(GenericAPIView):
    """
    API to list semesters of a course based on the course's semester_count
    with timetable template counts.

    Only the first `semester_count` semesters are returned. Example:
    semester_count = 3 -> Semester I, II, III. If semester_count is
    None/0/absent, all semesters of the course's course(s) are returned.

    POST /api/schedule/semester-list-by-course

    Request Body:
    {
        "course_id": 9,         # Required
        "academic_year_id": 1   # Optional (template count for a specific year)
    }

    Response:
    {
        "n": 1,
        "msg": "Semester list found successfully",
        "data": [
            {
                "id": 1,
                "semester_name": "Semester I",
                "semester_number": 1,
                "course_id": 2,
                "template_count": 2
            }
        ]
    }
    """
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        course_id = request_data.get('course_id')
        class_id = request_data.get('class_id')
        academic_year_id = request_data.get('academic_year_id')

        if course_id in (None, ''):
            response_ = {
                "n": 0,
                "msg": "course_id is required",
                "data": []
            }
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            else:
                return Response(response_, status=200)
        if class_id in (None, ''):
            response_ = {
                "n": 0,
                "msg": "class_id is required",
                "data": []
            }
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            else:
                return Response(response_, status=200)
            
        course_obj = Course.objects.filter(
            id=course_id,
            isActive=True,
            og_code=str(request.user.og_code)
        ).first()

        if course_obj is None:
            response_ = {
                "n": 0,
                "msg": "Course not found.",
                "data": []
            }
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            else:
                return Response(response_, status=200)


        class_semesters=ClassGroup.objects.filter(id=class_id,isActive=True,og_code=str(request.user.og_code)).fisrt()
        if class_semesters is None:
            response_ = {
                "n": 0,
                "msg": "Semesters not found.",
                "data": []
            }
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            else:
                return Response(response_, status=200)

        semester_ids = class_semesters.semester_ids

        class_groups = ClassGroup.objects.filter(
            id__in=CourseClass.objects.filter(
                course_id=course_id,
                isActive=True
            ).values_list('class_id', flat=True),
            isActive=True
        )

        semester_ids = []
        for cg in class_groups:
            for sem_id in (cg.semester_ids or []):
                semester_ids.append(sem_id)
        semester_ids = list(set(semester_ids))

        if not semester_ids:
            response_ = {
                "n": 1,
                "msg": "No semesters found for the course.",
                "data": []
            }
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            else:
                return Response(response_, status=200)

        semester_obj = Semester.objects.filter(
            id__in=semester_ids,
            isActive=True
        ).order_by('semester_number')

        if semester_count:
            semester_obj = semester_obj[:int(semester_count)]

        class_ids_by_semester = {}
        for cg in class_groups:
            for sem_id in (cg.semester_ids or []):
                class_ids_by_semester.setdefault(sem_id, []).append(cg.id)

        semester_data = []
        for sem in semester_obj:
            class_ids = class_ids_by_semester.get(sem.id, [])

            template_qs = TimetableTemplate.objects.filter(
                class_group_id__in=class_ids,
                isActive=True
            )
            if academic_year_id not in (None, ''):
                template_qs = template_qs.filter(
                    academic_year_id=academic_year_id
                )

            semester_data.append({
                "id": sem.id,
                "semester_name": sem.semester_name,
                "semester_number": sem.semester_number,
                "course_id": course_id,
                "template_count": template_qs.count()
            })

        response_ = {
            "n": 1,
            "msg": "Semester list found successfully",
            "data": semester_data
        }

        if encrypted_header == "1":
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata, status=200)
        else:
            return Response(response_, status=200)


class TimetableTimeTableByFilters(GenericAPIView):
    """
    Fetch timetable rows by template / academic year / semester / class / course.
    This matches the actual DB schema in schedule.models.TimetableTemplate:
    - academic_year_id
    - class_group_id
    - template_name
    """
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        template_id = request_data.get('template_id')
        academic_year_id = request_data.get('academic_year_id')
        semester_id = request_data.get('semester_id') or request_data.get('semester_id')
        class_id = request_data.get('class_id')
        course_id = request_data.get('course_id')

        template_queryset = TimetableTemplate.objects.filter(isActive=True, og_code=str(request.user.og_code))
        if course_id not in (None, ''):
            template_queryset = template_queryset.filter(course_id=course_id)

        if template_id not in (None, ''):
            template_queryset = template_queryset.filter(id=template_id)
        if academic_year_id not in (None, ''):
            template_queryset = template_queryset.filter(academic_year_id=academic_year_id)
        if semester_id not in (None, ''):
            try:
                semester_id = int(semester_id)
            except (TypeError, ValueError):
                result = {"n": 0, "msg": "Semester ID must be an integer.", "data": []}
                return Response(encrypt_data(json.dumps(result)) if encrypted_header == "1" else result)
            template_queryset = template_queryset.filter(semester_id=semester_id)
        if class_id not in (None, ''):
            template_queryset = template_queryset.filter(class_group_id=class_id)

        if not template_queryset.exists():
            response_ = {
                "n": 0,
                "msg": "No timetable template found for the given filters",
                "data": []
            }
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            return Response(response_, status=200)

        day_names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        result = []
        templates = list(template_queryset.order_by('-createdAt'))

        class_group_map = {
            cg.id: cg
            for cg in ClassGroup.objects.filter(
                id__in={t.class_group_id for t in templates},
                isActive=True
            )
        }
        semester_ids_all = {template.semester_id for template in templates}
        semester_map = {
            s.id: s
            for s in Semester.objects.filter(
                id__in=semester_ids_all,
                isActive=True
            )
        }
        year_map = {
            y.id: y
            for y in AcademicYear.objects.filter(
                id__in={t.academic_year_id for t in templates},
                isActive=True
            )
        }

        slots_qs = TimetableSlot.objects.filter(
            timetable_template_id__in=[t.id for t in templates],
            isActive=True, og_code=str(request.user.og_code)
        ).order_by('day_of_week', 'period_number')

        slot_list = list(slots_qs)

        subject_map = {
            str(subject.id): subject.subject_name
            for subject in Subject.objects.filter(
                id__in={int(slot.subject_id) for slot in slot_list if str(slot.subject_id).isdigit()},
                isActive=True, og_code=str(request.user.og_code),
            )
        }

        faculty_ids = set()
        for slot in slot_list:
            if slot.faculty_id in (None, ''):
                continue
            try:
                uuid.UUID(str(slot.faculty_id).strip())
            except (AttributeError, TypeError, ValueError):
                continue
            faculty_ids.add(str(slot.faculty_id))

        user_map = {
            str(u.id): u
            for u in UserAdmin.objects.filter(id__in=faculty_ids, isActive=True, og_code=str(request.user.og_code))
        }

        def faculty_name(faculty_id):
            if faculty_id in (None, ''):
                return ""
            user = user_map.get(str(faculty_id))
            if user is None:
                return ""
            if getattr(user, 'user_type', None) == 5:
                return f"{user.first_name or ''} {user.last_name or ''}".strip()
            return user.name or ""

        slots_by_template = {}
        for slot in slot_list:
            slots_by_template.setdefault(slot.timetable_template_id, []).append(slot)

        for template_obj in templates:
            class_group = class_group_map.get(template_obj.class_group_id)
            semester_id = template_obj.semester_id
            semester_obj = semester_map.get(semester_id)
            year_obj = year_map.get(template_obj.academic_year_id)

            template_slots = slots_by_template.get(template_obj.id, [])

            slots_by_day = {}
            for slot in template_slots:
                day_index = slot.day_of_week
                if day_index not in slots_by_day:
                    slots_by_day[day_index] = []

                slots_by_day[day_index].append({
                    "id": slot.id,
                    "period_number": slot.period_number,
                    "start_time": slot.start_time,
                    "end_time": slot.end_time,
                    "course_id": template_obj.course_id,
                    "subject_id": slot.subject_id,
                    "subject_name": subject_map.get(slot.subject_id, ""),
                    "faculty_id": slot.faculty_id,
                    "faculty_name": faculty_name(slot.faculty_id),
                    "entry_for": slot.entry_for,
                    "lecture_type": slot.lecture_type,
                })

            timetable_rows = []
            for day in range(7):
                lectures = slots_by_day.get(day, [])
                timetable_rows.append({
                    "day_of_week": day,
                    "day_name": day_names[day] if 0 <= day < len(day_names) else "",
                    "lectures": lectures
                })

            class_name = ""
            if class_group:
                class_name = " ".join(part for part in [class_group.class_name, class_group.division] if part).strip()

            result.append({
                "template_id": template_obj.id,
                "template_name": template_obj.template_name,
                "academic_year_id": template_obj.academic_year_id,
                "academic_year_name": year_obj.academic_year_name if year_obj else "",
                "semester_id": semester_id,
                "semester_name": semester_obj.semester_name if semester_obj else "",
                "class_id": template_obj.class_group_id,
                "class_name": class_name,
                "slots": timetable_rows,
                "total_lectures": sum(len(v) for v in slots_by_day.values())
            })

        response_ = {
            "n": 1,
            "msg": "Timetable found successfully",
            "data": result[0] if len(result) == 1 else result
        }

        if encrypted_header == "1":
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata, status=200)
        return Response(response_, status=200)


class TemplateDetails(GenericAPIView):
    """Backward-compatible template detail API using actual DB fields."""
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        template_id = request_data.get('template_id')
        if template_id in (None, ''):
            response_ = {"n": 0, "msg": "template_id is required", "data": []}
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            return Response(response_, status=200)

        template_obj = TimetableTemplate.objects.filter(id=template_id, isActive=True, og_code=str(request.user.og_code)).first()
        if template_obj is None:
            response_ = {"n": 0, "msg": "Template not found", "data": []}
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            return Response(response_, status=200)

        class_group = ClassGroup.objects.filter(id=template_obj.class_group_id, isActive=True, og_code=template_obj.og_code).first()
        class_semester_id = template_obj.semester_id
        semester_obj = None
        if class_semester_id is not None:
            semester_obj = Semester.objects.filter(id=class_semester_id, isActive=True).first()
        year_obj = AcademicYear.objects.filter(id=template_obj.academic_year_id, isActive=True,og_code=str(request.user.og_code)).first()
        course_obj = Course.objects.filter(id=template_obj.course_id, isActive=True,og_code=str(request.user.og_code)).first()



        course_name = ""
        if course_obj:
            course_name = " ".join(part for part in [course_obj.course_name, course_obj.course_code] if part).strip()


        class_name = ""
        if class_group:
            class_name = " ".join(part for part in [class_group.class_name, class_group.division] if part).strip()


        slots_qs = TimetableSlot.objects.filter(timetable_template_id=template_obj.id, isActive=True, og_code=template_obj.og_code).order_by('day_of_week', 'period_number')
        day_names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        day_map = {idx: [] for idx in range(7)}

        slot_list = list(slots_qs)

        def normalize_subject_id(value):
            if value is None or isinstance(value, bool):
                return None

            text = str(value).strip()
            if not text:
                return None

            try:
                subject_id = int(text)
            except (TypeError, ValueError):
                return None

            # Valid positive PostgreSQL bigint ID.
            if not 0 < subject_id <= 9223372036854775807:
                return None

            return subject_id


        subject_ids = {
            subject_id
            for slot in slot_list
            if (subject_id := normalize_subject_id(slot.subject_id)) is not None
        }

        subject_map = {
            subject.id: subject
            for subject in Subject.objects.filter(
                id__in=subject_ids,
                og_code=template_obj.og_code,
            )
        }

        faculty_ids = set()
        for slot in slot_list:
            if slot.faculty_id in (None, ''):
                continue
            try:
                uuid.UUID(str(slot.faculty_id).strip())
            except (AttributeError, TypeError, ValueError):
                continue
            faculty_ids.add(str(slot.faculty_id))

        user_map = {
            str(u.id): u
            for u in UserAdmin.objects.filter(id__in=faculty_ids, isActive=True, og_code=template_obj.og_code)
        }

        visits = list(VisitingLecture.objects.filter(
            og_code=template_obj.og_code, host_college_id=template_obj.college_id,
            isActive=True, status="APPROVED", lecture_date__gte=timezone.localdate(),
            slot_id__in=[slot.id for slot in slot_list],
        ).order_by("lecture_date", "id"))
        guest_names = {str(user.id): " ".join(filter(None, [user.first_name, user.last_name])) or user.name or user.username
                       for user in UserAdmin._base_manager.filter(og_code=template_obj.og_code, pk__in={item.faculty_id for item in visits})}
        next_guests = {}
        for visit in visits:
            next_guests.setdefault(visit.slot_id, {"date": visit.lecture_date.isoformat(), "name": guest_names.get(visit.faculty_id)})

        batch_names = dict(PracticalBatch.objects.filter(
            id__in={slot.batch_id for slot in slot_list if slot.batch_id}, og_code=template_obj.og_code,
        ).values_list("id", "name"))
        extra_names = {}
        team_rows = list(BatchTeacher.objects.filter(slot_id__in=[slot.pk for slot in slot_list]).values_list("slot_id", "faculty_id"))
        members = {str(member.pk): person_name(member) for member in UserAdmin.objects.filter(
            pk__in=[key for _, key in team_rows], og_code=request.user.og_code)}
        for pk, key in team_rows:
            if key in members:
                extra_names.setdefault(pk, []).append(members[key])
        for slot in slot_list:
            subject_obj = subject_map.get(normalize_subject_id(slot.subject_id))
            faculty_name = ""
            user = user_map.get(str(slot.faculty_id))
            if user is not None:
                if getattr(user, 'user_type', None) == 5:
                    faculty_name = f"{user.first_name or ''} {user.last_name or ''}".strip()
                else:
                    faculty_name = user.name or ""

            day_map.setdefault(slot.day_of_week, []).append({
                "id": slot.id,
                "period_number": slot.period_number,
                "start_time": slot.start_time,
                "end_time": slot.end_time,
                "subject_id": slot.subject_id,
                "subject_name": subject_obj.subject_name if subject_obj else "",
                "faculty_id": slot.faculty_id,
                "faculty_name": ", ".join(filter(None, [faculty_name, *extra_names.get(slot.pk, [])])),
                "room_number": slot.room_number,
                "batch_id": slot.batch_id,
                "batch_name": batch_names.get(slot.batch_id, ""),
                "next_guest": next_guests.get(slot.id),
                "entry_for": slot.entry_for,
                "lecture_type": slot.lecture_type,
            })

        slots_data = [{
            "day_of_week": day,
            "day_name": day_names[day] if 0 <= day < len(day_names) else "",
            "lectures": day_map.get(day, [])
        } for day in range(7) if day_map.get(day)]

        response_ = {
            "n": 1,
            "msg": "Template details found successfully",
            "data": {
                "template_id": template_obj.id,
                "template_name": template_obj.template_name,
                "academic_year_id": template_obj.academic_year_id,
                "academic_year_name": year_obj.academic_year_name if year_obj else "",
                "semester_id": class_semester_id,
                "semester_name": semester_obj.semester_name if semester_obj else "",
                "class_id": template_obj.class_group_id,
                "class_name": class_name,
                "course_id": template_obj.course_id,
                "course_name": course_name,
                "total_lectures": len(slot_list),
                "effective_from": template_obj.effective_from.isoformat() if template_obj.effective_from else None,
                "effective_to": template_obj.effective_to.isoformat() if template_obj.effective_to else None,
                "slots": slots_data,
            }
        }

        if encrypted_header == "1":
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata, status=200)
        return Response(response_, status=200)

class TemplateDelete(GenericAPIView):
    """Backward-compatible template detail API using actual DB fields."""
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    @transaction.atomic
    def post(self, request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        template_id = request_data.get('template_id')
        if template_id in (None, ''):
            response_ = {"n": 0, "msg": "template_id is required", "data": []}
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            return Response(response_, status=200)

        template_obj = TimetableTemplate.objects.filter(id=template_id, isActive=True, og_code=str(request.user.og_code)).first()
        if template_obj is None:
            response_ = {"n": 0, "msg": "Template not found", "data": []}
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            return Response(response_, status=200)
        template_slots = TimetableSlot.objects.filter(timetable_template_id=template_obj.id, og_code=template_obj.og_code)
        list(template_slots.select_for_update().order_by("id").values_list("id", flat=True))
        if VisitingLecture.objects.filter(og_code=template_obj.og_code, slot_id__in=template_slots.values("pk"),
                                          isActive=True, status="APPROVED").exists():
            result = {"n": 0, "msg": "Cancel approved guest lectures before removing the timetable.", "data": []}
            if encrypted_header == "1":
                return Response(encrypt_data(json.dumps(result)))
            return Response(result)
        if LectureEntry.objects.filter(
            timetable_slot_id__in=template_slots.values("id"),
            isActive=True, og_code=template_obj.og_code,
        ).exists():
            result = {"n": 0, "msg": "This template has recorded lectures and cannot be removed.", "data": []}
            if encrypted_header == "1":
                return Response(encrypt_data(json.dumps(result)))
            return Response(result)
        template_obj.isActive=False
        template_obj.save()

        slots_qs = TimetableSlot.objects.filter(timetable_template_id=template_obj.id, isActive=True, og_code=template_obj.og_code).order_by('day_of_week', 'period_number').update(isActive=False)

        response_ = {
            "n": 1,
            "msg": "Template deleted successfully",
            "data": {
                "template_id": template_obj.id,
                "template_name": template_obj.template_name,
                "academic_year_id": template_obj.academic_year_id,
                "class_id": template_obj.class_group_id,
                "course_id": template_obj.course_id,
            }
        }

        if encrypted_header == "1":
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata, status=200)
        return Response(response_, status=200)


class TemplateValidityInput(serializers.Serializer):
    template_id = serializers.IntegerField(min_value=1)
    effective_from = serializers.DateField(allow_null=True)
    effective_to = serializers.DateField(allow_null=True)


class TemplateValidity(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    @transaction.atomic
    def post(self, request):
        fields = TemplateValidityInput(data=request.data)
        fields.is_valid(raise_exception=True)
        values = fields.validated_data
        start, end = values["effective_from"], values["effective_to"]
        if start and end and start > end:
            return Response({"n": 0, "msg": "End date must be on or after the start date."}, status=400)
        template = TimetableTemplate.objects.select_for_update().filter(
            id=values["template_id"], og_code=request.user.og_code, isActive=True,
        ).first()
        if template is None:
            return Response({"n": 0, "msg": "Timetable template not found."}, status=404)
        slots = TimetableSlot.objects.filter(timetable_template_id=template.id, isActive=True, og_code=template.og_code)
        list(slots.select_for_update().order_by("id").values_list("id", flat=True))
        guests = VisitingLecture.objects.filter(slot_id__in=slots.values("pk"), og_code=template.og_code, isActive=True, status="APPROVED")
        if (start and guests.filter(lecture_date__lt=start).exists()) or (end and guests.filter(lecture_date__gt=end).exists()):
            return Response({"n": 0, "msg": "The validity dates must include approved guest lectures."}, status=400)
        entries = LectureEntry.objects.filter(timetable_slot_id__in=slots.values("pk"), og_code=template.og_code, isActive=True)
        if (start and entries.filter(lecture_date__lt=start).exists()) or (end and entries.filter(lecture_date__gt=end).exists()):
            return Response({"n": 0, "msg": "The validity dates must still include all recorded lectures."}, status=400)
        template.effective_from, template.effective_to = start, end
        for slot in slots.exclude(faculty_id=""):
            slot_start, slot_end = optional_period_time(slot.start_time), optional_period_time(slot.end_time)
            members = [slot.faculty_id, *slot.additional_teachers.values_list("faculty_id", flat=True)]
            if slot_start and slot_end and any(faculty_has_slot_conflict(template, slot, key, slot_start, slot_end) for key in members):
                return Response({"n": 0, "msg": "The new dates would create overlapping faculty lectures."}, status=400)
        template.updatedAt = timezone.now()
        template.updatedBy = str(request.user.id)
        template.save(update_fields=["effective_from", "effective_to", "updatedAt", "updatedBy"])
        return Response({"n": 1, "msg": "Timetable validity saved."})


def parse_period_time(value):
    """Parse a time string (24h 'HH:MM' or 12h 'hh:mm AM/PM') into datetime.time."""
    value = str(value or "").strip()
    for fmt in ("%I:%M %p", "%I:%M%p", "%H:%M", "%H:%M:%S"):
        try:
            return datetime.strptime(value, fmt).time()
        except ValueError:
            continue
    raise ValueError("Invalid time format")


def optional_period_time(value):
    try:
        return parse_period_time(value)
    except ValueError:
        return None


def build_period_times(start_time_str, duration_minutes, count):
    """Return a list of (start_time, end_time) 'HH:MM' strings for `count` periods."""
    base = datetime.combine(date.today(), parse_period_time(start_time_str))
    times = []
    for i in range(count):
        start_dt = base + timedelta(minutes=i * duration_minutes)
        end_dt = start_dt + timedelta(minutes=duration_minutes)
        times.append((start_dt.strftime("%H:%M"), end_dt.strftime("%H:%M")))
    return times


class AddTemplate(GenericAPIView):
    """Create a scoped timetable and its weekly slot grid in one transaction."""

    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    @transaction.atomic
    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        def respond(n, msg, data=None):
            payload = {"n": n, "msg": msg, "data": [] if data is None else data}
            if request.headers.get("encrypted") == "1":
                return Response(encrypt_data(json.dumps(payload)))
            return Response(payload)

        name = str(request_data.get("template_name") or "").strip()
        if not name or len(name) > 150:
            return respond(0, "template_name is required and must not exceed 150 characters")
        ids = {}
        aliases = {
            "academic_year_id": "academic_year", "course_id": "courseid",
            "class_group_id": "class_groupid", "semester_id": "semester",
        }
        for field, alias in aliases.items():
            raw = request_data.get(field) or request_data.get(alias)
            if raw in (None, ""):
                return respond(0, f"{field} is required")
            if not str(raw).isascii() or not str(raw).isdigit() or len(str(raw)) > 18 or int(raw) < 1:
                return respond(0, f"{field} must be a positive integer")
            ids[field] = int(raw)

        org = str(request.user.og_code)
        academic = AcademicYear.objects.filter(pk=ids["academic_year_id"], og_code=org, isActive=True).first()
        if academic is None:
            return respond(0, "Academic year not found")
        course = Course.objects.filter(pk=ids["course_id"], og_code=org, isActive=True).first()
        if course is None:
            return respond(0, "Course not found")
        group = ClassGroup.objects.select_for_update().filter(pk=ids["class_group_id"], og_code=org, isActive=True).first()
        if group is None:
            return respond(0, "Class not found")
        if not CourseClass.objects.filter(course_id=course.id, class_id=group.id, og_code=org, isActive=True).exists():
            return respond(0, "Class not available for this course")
        semester = Semester.objects.filter(pk=ids["semester_id"], isActive=True).first()
        if semester is None:
            return respond(0, "Semester not found")
        if str(semester.id) not in {str(value) for value in (group.semester_ids or [])}:
            return respond(0, "No class found for this semester")

        dates = {}
        for field, default in (
            ("effective_from", academic.start_date or timezone.localdate()),
            ("effective_to", academic.end_date),
        ):
            raw = request_data.get(field)
            try:
                dates[field] = date.fromisoformat(raw) if raw not in (None, "") else default
            except (TypeError, ValueError):
                return respond(0, f"{field} must be a valid date (YYYY-MM-DD)")
        if dates["effective_to"] and dates["effective_to"] < dates["effective_from"]:
            return respond(0, "effective_to cannot be before effective_from")

        ranges = {
            "periods_per_day": (7, 96), "period_duration_minutes": (60, 1440),
        }
        limits = {}
        for field, (default, maximum) in ranges.items():
            raw = request_data.get(field, default)
            if not str(raw).isascii() or not str(raw).isdigit() or len(str(raw)) > 4:
                return respond(0, f"{field} must be a positive integer")
            if not 1 <= int(raw) <= maximum:
                return respond(0, f"{field} must be at least 1" if int(raw) < 1 else f"{field} must be at most {maximum}")
            limits[field] = int(raw)

        days = request_data.get("days", [0, 1, 2, 3, 4, 5])
        if not isinstance(days, list) or not days or any(type(day) is not int or not 0 <= day <= 6 for day in days):
            return respond(0, "days must be between 0 and 6")
        days = sorted(set(days))
        start = optional_period_time(request_data.get("start_time", "09:00"))
        if start is None:
            return respond(0, "start_time must be a valid time (e.g. 09:00 or 09:00 AM)")
        number = limits["periods_per_day"]
        duration = limits["period_duration_minutes"]
        if start.hour * 60 + start.minute + number * duration >= 1440:
            return respond(0, "The final period must end before midnight")

        scope = {**ids, "og_code": org, "isActive": True}
        if TimetableTemplate.objects.filter(**scope).exists():
            return respond(0, "A timetable template already exists for this academic year, course, class, and semester")

        actor = str(request.user.id)
        template = TimetableTemplate.objects.create(**scope, **dates, template_name=name, created_by=actor, createdBy=actor)
        times = build_period_times(start.strftime("%H:%M"), duration, number)
        slots = TimetableSlot.objects.bulk_create([
            TimetableSlot(
                timetable_template_id=template.id, day_of_week=day, period_number=period,
                start_time=start_time, end_time=end_time, faculty_id="", room_number="", og_code=org,
            )
            for day in days
            for period, (start_time, end_time) in enumerate(times, start=1)
        ])
        return respond(1, "Template created successfully", {
            "template_id": template.id, "template_name": template.template_name,
            "academic_year_id": academic.id, "semester_id": semester.id, "semester_name": semester.semester_name,
            "class_group_id": group.id, "class_name": f"{group.class_name} {group.division or ''}".strip(),
            "course_id": course.id, "course_name": course.course_name,
            "effective_from": template.effective_from.isoformat(),
            "effective_to": template.effective_to.isoformat() if template.effective_to else None,
            "slots_count": len(slots),
            "slots": [{
                "id": slot.id, "day_of_week": slot.day_of_week, "period_number": slot.period_number,
                "start_time": slot.start_time, "end_time": slot.end_time, "subject_id": slot.subject_id,
            } for slot in slots],
        })


class AvailableFacultyListByTimeSlotSubject(GenericAPIView):
    
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        encrypted_header = ""
        if 'encrypted' in request.headers.keys():
            encrypted_header = request.headers.get('encrypted')

        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response


        # if request.user


        template_id = request_data.get('templateid') or request_data.get('template_id')
        if template_id is None or template_id =='':
            msg = 'template id not found'
            validation_status = False
            response_ = {"n": 0, "msg": msg, "data": []}
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            return Response(response_, status=200)
        
        subject_id = request_data.get('subjectid') or request_data.get('subject_id')
        start_time =  request_data.get('start_time')
        end_time =  request_data.get('end_time')
        print("template_id",template_id)

        template_obj=TimetableTemplate.objects.filter(id=template_id,isActive=True,og_code=str(request.user.og_code)).first()
        if template_obj is None:
            msg = 'template not found'
            validation_status = False
            response_ = {"n": 0, "msg": msg, "data": []}
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            return Response(response_, status=200)

        semester_id = template_obj.semester_id
        class_group_id = template_obj.class_group_id
        course_id =template_obj.course_id
        academic_year_id =template_obj.academic_year_id
        print("semester_id",semester_id)
        print("class_group_id",class_group_id)
        print("course_id",course_id)
        print("academic_year_id",academic_year_id)
        msg = ""
        validation_status = True

        if start_time in (None, ''):
            msg = 'start_time is required'
            validation_status = False
        elif end_time in (None, ''):
            msg = 'end_time is required'
            validation_status = False
        elif class_group_id in (None, ''):
            msg = 'class_group_id is required'
            validation_status = False
        elif semester_id in (None, ''):
            msg = 'semester is required'
            validation_status = False
        elif course_id in (None, ''):
            msg = 'course is required'
            validation_status = False
        elif academic_year_id in (None, ''):
            msg = 'academic_year_id is required'
            validation_status = False
        if not validation_status:
            response_ = {"n": 0, "msg": msg, "data": []}
            if encrypted_header == "1":
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata, status=200)
            return Response(response_, status=200)



        allocations = FacultyCourseAllocation.objects.filter(
            Q(semester_id=semester_id) | Q(semester_id__isnull=True),
            Q(class_id=class_group_id) | Q(class_id__isnull=True),
            academic_year_id=academic_year_id, isActive=True, og_code=str(request.user.og_code),
            course_id=course_id,
        )
        if subject_id:
            allocations = allocations.filter(subject_id=subject_id)
        faculty_ids = list(allocations.order_by().values_list('faculty_id', flat=True).distinct())
        candidates = UserAdmin.objects.filter(
            id__in=faculty_ids, role=5, isActive=True, deactivate=False, og_code=template_obj.og_code,
        ).order_by("first_name", "last_name")
        slot = None
        if request_data.get("slot_id"):
            slot = TimetableSlot.objects.filter(pk=request_data["slot_id"], timetable_template_id=template_obj.id,
                                                og_code=template_obj.og_code, isActive=True).first()
        start, end = optional_period_time(start_time), optional_period_time(end_time)
        data = []
        for candidate in candidates:
            candidate_id = str(candidate.id)
            if slot and start and end and start < end and faculty_has_slot_conflict(template_obj, slot, candidate_id, start, end):
                continue
            data.append({"id": candidate_id, "name": person_name(candidate),
                         "class_teacher": allocations.filter(faculty_id=candidate_id, class_id=class_group_id,
                                                             semester_id=semester_id).exists()})
        response_={
                    "n": 1,
                    "msg": 'Faculty list found successfully',
                    "data": data,
                }
        if encrypted_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)


class GetFacultyLecturesForTheDay(GenericAPIView):
    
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
        try:
            lecture_date = datetime.strptime(str(date), '%Y-%m-%d').date()
            academic_year_id, course_id, class_id, semester_id, subject_id = (
                int(value) for value in (academic_year_id, course_id, class_id, semester_id, subject_id)
            )
        except (TypeError, ValueError):
            response_ = {"n": 0, "msg": "Provide a valid lecture date and academic selection.", "data": []}
            if encrypted_header == "1":
                return Response(encrypt_data(json.dumps(response_)))
            return Response(response_)

        og_code = str(request.user.og_code)
        faculty_id = str(request.user.id)
        templates = TimetableTemplate.objects.filter(
            Q(effective_from__isnull=True) | Q(effective_from__lte=lecture_date),
            Q(effective_to__isnull=True) | Q(effective_to__gte=lecture_date),
            course_id=course_id, class_group_id=class_id, semester_id=semester_id,
            academic_year_id=academic_year_id, isActive=True, og_code=og_code,
        )
        slots = TimetableSlot.objects.filter(
            assigned_slot_filter(og_code, lecture_date, faculty_id),
            Q(pk__in=covers_for_day(og_code, lecture_date).filter(subject_id=subject_id).values("slot_id")) |
            (Q(subject_id=str(subject_id)) & ~Q(pk__in=covers_for_day(og_code, lecture_date).exclude(slot_id=None).values("slot_id"))),
            timetable_template_id__in=templates.values('id'),
            day_of_week=lecture_date.weekday(), isActive=True, og_code=og_code,
        ).order_by('period_number', 'id')
        entries = dict(LectureEntry.objects.filter(
            timetable_slot_id__in=slots.values('id'), lecture_date=lecture_date,
            faculty_id=faculty_id, og_code=og_code, isActive=True,
        ).values_list('timetable_slot_id', 'id'))
        executed_units = {}
        for entry_id, unit_id in LessonPlanExecution.objects.filter(
            lecture_entry_id__in=entries.values(), isActive=True, og_code=og_code,
        ).values_list('lecture_entry_id', 'lesson_plan_unit_id'):
            executed_units.setdefault(entry_id, []).append(unit_id)
        subject_name = Subject.objects.filter(pk=subject_id, og_code=og_code, isActive=True).values_list('subject_name', flat=True).first()
        data = TimetableSlotSerializer(slots, many=True).data
        for slot in data:
            slot['subject_id'] = str(subject_id)
            slot['subject_name'] = subject_name or ''
            slot['lecture_entry_id'] = entries.get(slot['id'])
            slot['executed_unit_ids'] = executed_units.get(slot['lecture_entry_id'], [])

        response_={
                    "n": 1,
                    "msg": 'Faculty Lecture list found successfully',
                    "data": data,
                }
        if encrypted_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)


def update_lesson_plan_progress(plan, faculty_id, now):
    statuses = list(LessonPlanUnit.objects.filter(
        lesson_plan_id=plan.id, isActive=True, og_code=plan.og_code,
    ).values_list('status', flat=True))
    if statuses and all(status == 'COMPLETE' for status in statuses):
        plan.status = 'COMPLETE'
    elif any(status in ('INCOMPLETE', 'COMPLETE') for status in statuses):
        plan.status = 'INCOMPLETE'
    else:
        plan.status = 'PENDING'
    plan.updatedAt = now
    plan.updatedBy = faculty_id
    plan.save(update_fields=['status', 'updatedAt', 'updatedBy'])


class LectureEntryResponseView(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def _respond(self, request, n, msg, data=None):
        payload = {
            "n": n,
            "msg": msg,
            "data": [] if data is None else data,
        }

        if request.headers.get("encrypted") == "1":
            payload = convert_decimals_to_float(payload)
            return Response(
                encrypt_data(json.dumps(payload)),
                status=200,
            )

        return Response(payload, status=200)


class SaveNewLectureEntry(LectureEntryResponseView):
    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        raw_units = request_data.get("lesson_plan_units")

        if isinstance(raw_units, str):
            try:
                raw_units = json.loads(raw_units)
            except (TypeError, ValueError):
                return self._respond(
                    request, 0,
                    "lesson_plan_units must contain valid JSON.",
                )

        # Support existing frontend field names.
        if isinstance(raw_units, list):
            raw_units = [
                {
                    **unit,
                    "status": unit.get("status") or unit.get("staus"),
                }
                if isinstance(unit, dict) else unit
                for unit in raw_units
            ]

        input_serializer = LectureEntryInputSerializer(data={
            "lecture_date": (
                request_data.get("lecture_date")
                or request_data.get("date")
            ),
            "academic_year_id": request_data.get("academic_year_id"),
            "course_id": request_data.get("course_id"),
            "class_id": request_data.get("class_id"),
            "semester_id": request_data.get("semester_id"),
            "subject_id": (
                request_data.get("subject_id")
                or request_data.get("subjectid")
            ),
            "timetable_slot_id": (
                request_data.get("timetable_slot_id")
                or request_data.get("timetable_lecture_id")
            ),
            "lesson_plan_units": raw_units,
            "teaching_method": request_data.get("teaching_method") or "",
            "remarks": request_data.get("remarks"),
        })

        if not input_serializer.is_valid():
            return self._respond(
                request, 0, "Validation failed.",
                input_serializer.errors,
            )

        values = input_serializer.validated_data
        lecture_date = values["lecture_date"]
        units_input = values["lesson_plan_units"]
        faculty_id = str(request.user.id)
        og_code = str(request.user.og_code)

        scope = {
            "academic_year_id": values["academic_year_id"],
            "course_id": values["course_id"],
            "class_id": values["class_id"],
            "semester_id": values["semester_id"],
        }

        try:
            with transaction.atomic():
                # Serialize saves for the same slot, including duplicates.
                slot = (
                    TimetableSlot.objects.select_for_update()
                    .filter(
                        id=values["timetable_slot_id"],
                        isActive=True,
                        og_code=og_code,
                    )
                    .first()
                )

                if slot is None or not teaches(slot, lecture_date, faculty_id) or subject_for_day(slot, lecture_date) != str(values["subject_id"]):
                    raise ValueError(
                        "Timetable lecture not found for this faculty "
                        "and subject."
                    )

                template = TimetableTemplate.objects.filter(
                    id=slot.timetable_template_id,
                    academic_year_id=values["academic_year_id"],
                    course_id=values["course_id"],
                    class_group_id=values["class_id"],
                    semester_id=values["semester_id"],
                    isActive=True,
                    og_code=og_code,
                ).first()

                if template is None:
                    raise ValueError(
                        "Timetable does not match the selected "
                        "academic year, course, class, and semester."
                    )

                if slot.day_of_week != lecture_date.weekday():
                    raise ValueError("Lecture date does not match the timetable day.")

                if (
                    template.effective_from
                    and lecture_date < template.effective_from
                ) or (
                    template.effective_to
                    and lecture_date > template.effective_to
                ):
                    raise ValueError(
                        "Lecture date is outside the timetable validity."
                    )

                if LectureEntry.objects.filter(
                    timetable_slot_id=slot.id,
                    lecture_date=lecture_date,
                    isActive=True,
                    og_code=og_code,
                ).exists():
                    raise ValueError("Lecture entry is already marked.")

                # Lock parent plans in a fixed order so progress updates
                # for different slots cannot overwrite one another.
                plans = list(
                    LessonPlan.objects.select_for_update()
                    .filter(
                        **scope,
                        subject_id=values["subject_id"],
                        prepared_by=faculty_id,
                        isActive=True,
                        og_code=og_code,
                    )
                    .order_by("id")
                )
                plan_map = {plan.id: plan for plan in plans}

                unit_ids = [item["unit_id"] for item in units_input]

                unit_map = {
                    unit.id: unit
                    for unit in (
                        LessonPlanUnit.objects.select_for_update()
                        .filter(
                            id__in=unit_ids,
                            lesson_plan_id__in=plan_map,
                            isActive=True,
                            og_code=og_code,
                        )
                        .order_by("id")
                    )
                }

                # Validate every unit before creating any records.
                for item in units_input:
                    unit = unit_map.get(item["unit_id"])

                    if unit is None:
                        raise ValueError(
                            f"Unit {item['unit_id']} does not belong "
                            "to your selected lesson plan."
                        )

                    if unit.status == "COMPLETE":
                        raise ValueError(
                            f"Unit {unit.id} is already complete."
                        )

                    if item['status'] == 'COMPLETE' and unit.status != 'INCOMPLETE':
                        raise ValueError(f"Record execution for unit {unit.id} before marking it complete.")

                    new_count = (
                        unit.completed_lectures
                        + item["lecture_count"]
                    )
                    if new_count > Decimal("9999.9"):
                        raise ValueError(
                            f"Lecture count exceeds the limit for unit "
                            f"{unit.id}."
                        )

                lecture = LectureEntry.objects.create(
                    **scope,
                    faculty_id=faculty_id,
                    timetable_slot_id=slot.id,
                    lecture_date=lecture_date,
                    start_time=slot.start_time,
                    end_time=slot.end_time,
                    teaching_method=values["teaching_method"],
                    lecture_status="COMPLETED",
                    remarks=values.get("remarks"),
                    created_by=faculty_id,
                    createdBy=faculty_id,
                    isActive=True,
                    og_code=og_code,
                )


                # Evaluate the queryset into a Python list instead of a SQL subquery.
                allocated_student_ids = list(
                    StudentSubjectAllocation.objects.filter(
                        academic_year_id=values["academic_year_id"],
                        course_id=values["course_id"],
                        class_id=values["class_id"],
                        semester_id=values["semester_id"],
                        subject_id=values["subject_id"],
                        isActive=True,
                        og_code=og_code,
                    )
                    .exclude(student_id__isnull=True)
                    .exclude(student_id="")
                    .values_list("student_id", flat=True)
                    .distinct()
                )

                if slot.batch_id and slot.lecture_type in ("PRACTICAL", "LAB"):
                    batch = PracticalBatch.objects.filter(
                        pk=slot.batch_id, og_code=og_code, isActive=True,
                        academic_year_id=lecture.academic_year_id, course_id=lecture.course_id,
                        class_id=lecture.class_id, semester_id=lecture.semester_id,
                    ).first()
                    if batch is None:
                        raise ValueError("The practical batch is unavailable for this lecture.")
                    batch_students = set(batch.student_ids)
                    allocated_student_ids = [student_id for student_id in allocated_student_ids if student_id in batch_students]

                # Convert stored strings into UUID values.
                valid_student_ids = []

                for student_id in allocated_student_ids:
                    try:
                        valid_student_ids.append(UUID(str(student_id).strip()))
                    except (ValueError, TypeError, AttributeError):
                        raise ValueError(
                            f"Invalid student UUID in StudentSubjectAllocation: "
                            f"{student_id}"
                        )

                student_ids = list(
                    Candidate.objects.filter(
                        id__in=valid_student_ids,
                        isActive=True,
                        og_code=og_code,
                    ).values_list("id", flat=True)
                )

                attendance_records = [
                    CandidateAttendance(
                        candidate_id=str(student_id),
                        timetable_slot_id=str(lecture.timetable_slot_id),
                        academic_year_id=str(lecture.academic_year_id),
                        course_id=str(lecture.course_id),
                        class_id=str(lecture.class_id),
                        semester_id=str(lecture.semester_id),
                        subject_id=str(values["subject_id"]),
                        faculty_id=faculty_id,
                        attendance_date=lecture.lecture_date,
                        absent=True,
                        isActive=True,
                        og_code=og_code,
                        createdBy=faculty_id,
                    )
                    for student_id in student_ids
                ]

                CandidateAttendance.objects.bulk_create(attendance_records)




                execution_data = []
                affected_plan_ids = set()
                now = timezone.now()

                for item in units_input:
                    unit = unit_map[item["unit_id"]]
                    credit = item["lecture_count"]

                    unit.completed_lectures += credit
                    unit.status = item["status"]
                    unit.updatedAt = now
                    unit.updatedBy = faculty_id
                    unit.save(update_fields=[
                        "completed_lectures",
                        "status",
                        "updatedAt",
                        "updatedBy",
                    ])

                    execution = LessonPlanExecution.objects.create(
                        lesson_plan_id=unit.lesson_plan_id,
                        lesson_plan_unit_id=unit.id,
                        lecture_entry_id=lecture.id,
                        executed_on=lecture_date,
                        lecture_count=credit,
                        topics_covered=(
                            item.get("topics_covered") or unit.topics
                        ),
                        remarks=item.get("remarks"),
                        completed_by=faculty_id,
                        createdBy=faculty_id,
                        isActive=True,
                        og_code=og_code,
                    )

                    affected_plan_ids.add(unit.lesson_plan_id)
                    execution_data.append({
                        "execution_id": execution.id,
                        "unit_id": unit.id,
                        "lesson_plan_id": unit.lesson_plan_id,
                        "status": unit.status,
                        "lecture_count": str(credit),
                        "completed_lectures": str(
                            unit.completed_lectures
                        ),
                    })

                plan_data = []

                for plan_id in sorted(affected_plan_ids):
                    plan = plan_map[plan_id]
                    update_lesson_plan_progress(plan, faculty_id, now)

                    plan_data.append({
                        "lesson_plan_id": plan.id,
                        "status": plan.status,
                    })

        except ValueError as exc:
            # The atomic block rolls back all changes on this exception.
            return self._respond(request, 0, str(exc))

        return self._respond(
            request,
            1,
            "New lecture entry marked successfully.",
            {
                "lecture_entry_id": lecture.id,
                "lecture_date": lecture.lecture_date.isoformat(),
                "timetable_slot_id": lecture.timetable_slot_id,
                "lecture_status": lecture.lecture_status,
                "units": execution_data,
                "lesson_plans": plan_data,
            },
        )



class CompleteSavedLectureUnit(LectureEntryResponseView):
    def post(self, request):
        request_data, error = handle_request_body(request)
        if error:
            return error
        try:
            lecture_id = serializers.IntegerField(min_value=1).run_validation(request_data.get('lecture_entry_id'))
            unit_id = serializers.IntegerField(min_value=1).run_validation(request_data.get('unit_id'))
        except serializers.ValidationError:
            return self._respond(request, 0, 'Select a saved lecture and an executed lesson plan unit')

        og_code = str(request.user.og_code)
        faculty_id = str(request.user.id)
        with transaction.atomic():
            lecture = LectureEntry.objects.filter(pk=lecture_id, faculty_id=faculty_id, og_code=og_code, isActive=True).first()
            if lecture is None:
                return self._respond(request, 0, 'Saved lecture not found')
            execution = LessonPlanExecution.objects.filter(
                lecture_entry_id=lecture.id, lesson_plan_unit_id=unit_id, og_code=og_code, isActive=True,
            ).first()
            if execution is None:
                return self._respond(request, 0, 'This unit was not executed in the selected lecture')

            plan = LessonPlan.objects.select_for_update().filter(
                pk=execution.lesson_plan_id, og_code=og_code, isActive=True,
            ).first()
            unit = LessonPlanUnit.objects.select_for_update().filter(
                pk=unit_id, lesson_plan_id=execution.lesson_plan_id, og_code=og_code, isActive=True,
            ).first()
            if plan is None or unit is None:
                return self._respond(request, 0, 'Lesson plan unit not found')
            if unit.status == 'COMPLETE':
                return self._respond(request, 1, 'Lesson plan unit is already complete')
            if unit.status != 'INCOMPLETE':
                return self._respond(request, 0, 'Only executed, incomplete units can be marked complete')

            now = timezone.now()
            unit.status = 'COMPLETE'
            unit.updatedAt = now
            unit.updatedBy = faculty_id
            unit.save(update_fields=['status', 'updatedAt', 'updatedBy'])
            update_lesson_plan_progress(plan, faculty_id, now)

        return self._respond(request, 1, 'Lesson plan unit marked complete')


class GetStidentsListForTheLecture(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def _respond(self, request, n, msg, data=None, lecture=None):
        response_ = {
            "n": n,
            "msg": msg,
            "data": [] if data is None else data,
        }

        if lecture is not None:
            response_["lecture"] = lecture

        if request.headers.get("encrypted") == "1":
            encdata = encrypt_data(
                json.dumps(convert_decimals_to_float(response_))
            )
            return Response(encdata, status=200)

        return Response(response_, status=200)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response

        og_code = str(request.user.og_code)
        faculty_id = str(request.user.id)
        register_entry = None
        if request_data.get("register_scope") == "college":
            admin = is_portal_admin(request.user)
            if not admin and not has_department_menu(request.user, "/admin/lecture-register"):
                return Response({"n": 0, "msg": "Administrator access required."}, status=403)
            entry_id = str(request_data.get("lecture_entry_id") or "")
            if not entry_id.isascii() or not entry_id.isdigit() or len(entry_id) > 18:
                return self._respond(request, 0, "A lecture register record is required.")
            register_entries = LectureEntry.objects.filter(
                pk=int(entry_id), lecture_status="COMPLETED", isActive=True, og_code=og_code,
            )
            if not admin:
                register_entries = register_entries.filter(course_id__in=department_courses(request.user))
            register_entry = register_entries.first()
            if register_entry is None:
                return self._respond(request, 0, "Lecture register record not found.")
            faculty_id = register_entry.faculty_id

        timetable_slot_id = register_entry.timetable_slot_id if register_entry else request_data.get("timetable_slot_id")
        lecture_date = register_entry.lecture_date.isoformat() if register_entry else request_data.get("lecture_date")

        if timetable_slot_id in (None, ""):
            return self._respond(
                request, 0, "Timetable slot id is required."
            )

        try:
            if isinstance(timetable_slot_id, bool):
                raise ValueError
            timetable_slot_id = int(str(timetable_slot_id))
            if timetable_slot_id < 1:
                raise ValueError
        except (TypeError, ValueError):
            return self._respond(
                request, 0,
                "Timetable slot id must be a positive integer."
            )

        if lecture_date in (None, ""):
            return self._respond(
                request, 0, "Lecture date is required."
            )

        try:
            lecture_date = date.fromisoformat(str(lecture_date))
        except (TypeError, ValueError):
            return self._respond(
                request, 0, "Lecture date must be YYYY-MM-DD."
            )

        slot = TimetableSlot.objects.filter(
            id=timetable_slot_id,
            og_code=og_code,
        ).first()

        if slot is None or (not register_entry and not slot.isActive):
            return self._respond(
                request, 0, "Timetable slot not found."
            )

        if not register_entry and slot.faculty_id in (None, ""):
            return self._respond(
                request, 0, "This lecture is not assigned to anyone."
            )

        slot.subject_id = subject_for_day(slot, lecture_date)
        if not register_entry and not teaches(slot, lecture_date, faculty_id):
            return self._respond(
                request, 0, "This lecture is not assigned to you."
            )

        if slot.subject_id in (None, ""):
            return self._respond(
                request, 0, "Subject is not assigned to this lecture."
            )

        if register_entry:
            scope = {
                field: getattr(register_entry, field)
                for field in ("academic_year_id", "course_id", "class_id", "semester_id")
            }
            lecture_entry = register_entry
        else:
            template = TimetableTemplate.objects.filter(
                id=slot.timetable_template_id, isActive=True, og_code=og_code,
            ).first()
            if template is None:
                return self._respond(request, 0, "Timetable template not found.")
            scope = {
                "academic_year_id": template.academic_year_id,
                "course_id": template.course_id,
                "class_id": template.class_group_id,
                "semester_id": template.semester_id,
            }

        for field, value in scope.items():
            if value in (None, ""):
                return self._respond(
                    request, 0, f"{field} is required."
                )

        if not register_entry:
            lecture_entry = LectureEntry.objects.filter(
                **scope, lecture_date=lecture_date, faculty_id=faculty_id,
                timetable_slot_id=slot.id, isActive=True, og_code=og_code,
            ).first()

        if lecture_entry is None:
            return self._respond(
                request, 0, "Please mark lecture entry first."
            )

        attendance_scope = {field: str(value) for field, value in scope.items()}
        attendance_history = CandidateAttendance.objects.filter(
            **attendance_scope,
            subject_id=str(slot.subject_id), attendance_date__lte=lecture_date,
            isActive=True, og_code=og_code,
        )
        current = {
            row.candidate_id: row for row in attendance_history.filter(
                timetable_slot_id=str(slot.id), attendance_date=lecture_date, faculty_id=faculty_id,
            ).order_by('id')
        }
        candidate_ids = []
        for candidate_id in current:
            try:
                candidate_ids.append(UUID(str(candidate_id)))
            except (TypeError, ValueError):
                continue

        candidates = Candidate.objects.filter(
            id__in=candidate_ids, isActive=True, og_code=og_code,
        ).order_by('roll_number', 'first_name', 'last_name', 'id').values(
            'id', 'first_name', 'middle_name', 'last_name', 'abc_id', 'roll_number',
            'admission_number', 'university_prn', 'profile_pic',
        )

        # Saving a lecture initializes attendance as absent. Only marked
        # records, including older present records, count in the percentage.
        summary_map = {
            row['candidate_id']: row for row in attendance_history.filter(
                Q(updatedAt__isnull=False) | Q(absent=False), candidate_id__in=current,
            ).order_by().values('candidate_id').annotate(
                total=Count('id'), present=Count('id', filter=Q(absent=False)),
            )
        }

        candidate_data = list(candidates)
        for student in candidate_data:
            student_id = str(student['id'])
            student['id'] = student_id
            attendance = current[student_id]
            summary = summary_map.get(student_id, {})
            total = summary.get('total', 0)
            present = summary.get('present', 0)
            marked = attendance.updatedAt is not None or not attendance.absent

            student.update(
                total_lectures=total,
                present_lectures=present,
                absent_lectures=total - present,
                attendance_percentage=round(present * 100 / total, 2) if total else None,
                attendance_id=attendance.id,
                absent=attendance.absent if marked else None,
                status=('Absent' if attendance.absent else 'Present') if marked else 'Not Marked',
            )

        lecture = {
            **scope,
            'id': lecture_entry.id,
            'date': lecture_date.isoformat(),
            'timetable_slot_id': slot.id,
            'period_number': slot.period_number,
            'start_time': lecture_entry.start_time,
            'end_time': lecture_entry.end_time,
            'subject_name': Subject.objects.filter(pk=slot.subject_id, og_code=og_code).values_list('subject_name', flat=True).first(),
            'class_name': ClassGroup.objects.filter(pk=lecture_entry.class_id, og_code=og_code).values_list('class_name', flat=True).first(),
            'course_name': Course.objects.filter(pk=lecture_entry.course_id, og_code=og_code).values_list('course_name', flat=True).first(),
            'semester_name': Semester.objects.filter(pk=lecture_entry.semester_id).values_list('semester_name', flat=True).first(),
            'academic_year_name': AcademicYear.objects.filter(pk=lecture_entry.academic_year_id).values_list('academic_year_name', flat=True).first(),
            'subject_id': int(slot.subject_id),
        }
        return self._respond(request, 1, 'Candidate list found successfully.', candidate_data, lecture)


class ExecutedLectureFilterSerializer(serializers.Serializer):
    academic_year_id = serializers.IntegerField(
        required=False, min_value=1
    )
    from_date = serializers.DateField(
        required=False, input_formats=["%Y-%m-%d"]
    )
    to_date = serializers.DateField(
        required=False, input_formats=["%Y-%m-%d"]
    )
    course_id = serializers.IntegerField(required=False, min_value=1)
    class_id = serializers.IntegerField(required=False, min_value=1)
    semester_id = serializers.IntegerField(required=False, min_value=1)
    subject_id = serializers.IntegerField(required=False, min_value=1)
    lecture_type = serializers.CharField(required=False, max_length=30)
    search = serializers.CharField(required=False, max_length=150)
    sort = serializers.ChoiceField(
        choices=("newest", "oldest", "subject", "class"), default="newest"
    )
    faculty_id = serializers.UUIDField(required=False)

    def validate(self, values):
        from_date = values.get("from_date")
        to_date = values.get("to_date")

        if from_date and to_date and from_date > to_date:
            raise serializers.ValidationError(
                "From date cannot be after to date."
            )

        if "lecture_type" in values:
            values["lecture_type"] = (
                values["lecture_type"].strip().upper()
            )

        return values


class ExecutedLectureEntryList(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    pagination_class = CustomPagination
    def _respond(self, request, n, msg, data=None):
        payload = {
            "n": n,
            "msg": msg,
            "data": [] if data is None else data,
        }

        if request.headers.get("encrypted") == "1":
            return Response(
                encrypt_data(
                    json.dumps(convert_decimals_to_float(payload))
                ),
                status=200,
            )

        return Response(payload, status=200)

    def post(self, request):
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        college_register = request_data.get("register_scope") == "college"
        admin = is_portal_admin(request.user)
        if college_register and not admin and not has_department_menu(request.user, "/admin/lecture-register"):
            return Response({"n": 0, "msg": "Administrator access required."}, status=403)

        # Allow empty dropdown/date values to mean "no filter".
        filter_fields = (
            "academic_year_id",
            "from_date",
            "to_date",
            "course_id",
            "class_id",
            "semester_id",
            "subject_id",
            "lecture_type",
            "search",
            "sort",
            "faculty_id",
        )

        filter_data = {
            field: request_data.get(field)
            for field in filter_fields
            if request_data.get(field) not in (None, "")
        }

        input_serializer = ExecutedLectureFilterSerializer(
            data=filter_data
        )

        if not input_serializer.is_valid():
            return self._respond(
                request, 0, "Validation failed.",
                input_serializer.errors,
            )

        filters = input_serializer.validated_data
        og_code = str(request.user.og_code)
        faculty_id = str(request.user.id)

        lectures = LectureEntry.objects.filter(
            lecture_status="COMPLETED",
            isActive=True,
            og_code=og_code,
        )
        if not college_register:
            lectures = lectures.filter(faculty_id=faculty_id)
        else:
            if not admin:
                lectures = lectures.filter(course_id__in=department_courses(request.user))
            if "faculty_id" in filters:
                lectures = lectures.filter(faculty_id=str(filters["faculty_id"]))
        for field in (
            "academic_year_id",
            "course_id",
            "class_id",
            "semester_id",
        ):
            if field in filters:
                lectures = lectures.filter(
                    **{field: filters[field]}
                )

        if "from_date" in filters:
            lectures = lectures.filter(
                lecture_date__gte=filters["from_date"]
            )
        if "to_date" in filters:
            lectures = lectures.filter(
                lecture_date__lte=filters["to_date"]
            )
        tenant_slots = TimetableSlot.objects.filter(og_code=og_code)
        tenant_subjects = Subject.objects.filter(og_code=og_code)
        tenant_classes = ClassGroup.objects.filter(og_code=og_code)
        tenant_courses = Course.objects.filter(og_code=og_code)

        from attendance.models import LeaveAdjacentLecture
        from django.db.models.functions import Coalesce
        override = LeaveAdjacentLecture.objects.filter(
            og_code=og_code, slot_id=OuterRef("timetable_slot_id"), lecture_date=OuterRef("lecture_date"),
            status="RESCHEDULED", isActive=True, subject_id__isnull=False,
        ).values("subject_id")[:1]
        original = tenant_slots.filter(id=OuterRef("timetable_slot_id")).values("subject_id")[:1]
        lectures = lectures.annotate(register_subject_id=Coalesce(
            Cast(Subquery(override), output_field=CharField()), Subquery(original), output_field=CharField(),
        ))
        if "subject_id" in filters:
            lectures = lectures.filter(register_subject_id=str(filters["subject_id"]))
        if "lecture_type" in filters:
            lectures = lectures.filter(timetable_slot_id__in=tenant_slots.filter(
                lecture_type__iexact=filters["lecture_type"]).values("id"))
        if search := filters.get("search"):
            subject_matches = tenant_subjects.filter(subject_name__icontains=search)
            subject_matches = subject_matches.annotate(
                slot_subject_id=Cast("id", output_field=CharField())
            )
            searched_slots = tenant_slots.filter(
                Q(lecture_type__icontains=search)
            )
            lectures = lectures.filter(
                Q(register_subject_id__in=subject_matches.values("slot_subject_id"))
                | Q(timetable_slot_id__in=searched_slots.values("id"))
                | Q(course_id__in=tenant_courses.filter(course_name__icontains=search).values("id"))
                | Q(class_id__in=tenant_classes.filter(class_name__icontains=search).values("id"))
                | Q(teaching_method__icontains=search)
            )

        sort = filters["sort"]
        ordering = ("-lecture_date", "-id")
        if sort == "oldest":
            ordering = ("lecture_date", "id")
        elif sort == "class":
            class_name = tenant_classes.filter(id=OuterRef("class_id")).values("class_name")[:1]
            lectures = lectures.annotate(register_sort_name=Subquery(class_name))
            ordering = ("register_sort_name", *ordering)
        elif sort == "subject":
            subject_name = tenant_subjects.annotate(
                slot_subject_id=Cast("id", output_field=CharField())
            ).filter(slot_subject_id=OuterRef("register_subject_id")).values("subject_name")[:1]
            lectures = lectures.annotate(
                register_sort_name=Subquery(subject_name),
            )
            ordering = ("register_sort_name", *ordering)

        lectures = lectures.order_by(*ordering)
        # Paginate before loading names and execution counts.
        page = self.paginate_queryset(lectures)
        lecture_list = list(page if page is not None else lectures)
        lecturers = {}
        if college_register:
            faculty_ids = set()
            for lecture in lecture_list:
                try:
                    faculty_ids.add(uuid.UUID(lecture.faculty_id))
                except (TypeError, ValueError):
                    continue
            lecturers = {str(user.id): person_name(user) for user in UserAdmin.objects.filter(
                id__in=faculty_ids, og_code=og_code,
            )}

        # Batch lookups avoid queries inside the response loop.
        slots = {
            slot.id: slot
            for slot in TimetableSlot.objects.filter(
                id__in={
                    lecture.timetable_slot_id
                    for lecture in lecture_list
                    if lecture.timetable_slot_id is not None
                },
                og_code=og_code,
            )
        }

        academic_years = {
            obj.id: obj.academic_year_name
            for obj in AcademicYear.objects.filter(
                id__in={x.academic_year_id for x in lecture_list},
                og_code=og_code,
            )
        }

        courses = {
            obj.id: obj.course_name
            for obj in Course.objects.filter(
                id__in={x.course_id for x in lecture_list},
                og_code=og_code,
            )
        }

        classes = {
            obj.id: obj.class_name
            for obj in ClassGroup.objects.filter(
                id__in={x.class_id for x in lecture_list},
                og_code=og_code,
            )
        }

        semesters = {
            obj.id: obj.semester_name
            for obj in Semester.objects.filter(
                id__in={x.semester_id for x in lecture_list},
            )
        }

        subject_ids = {int(row.register_subject_id) for row in lecture_list if str(row.register_subject_id).isdigit()}

        subjects = {
            str(obj.id): obj.subject_name
            for obj in Subject.objects.filter(
                id__in=subject_ids,
                og_code=og_code,
            )
        }

        executions = list(LessonPlanExecution.objects.filter(
            lecture_entry_id__in=[lecture.id for lecture in lecture_list],
            isActive=True,
            og_code=og_code,
        ).order_by("lesson_plan_id", "lesson_plan_unit_id", "id"))
        units = LessonPlanUnit.objects.filter(
            id__in={execution.lesson_plan_unit_id for execution in executions},
            og_code=og_code,
        ).in_bulk()
        executions_by_lecture = defaultdict(list)
        for execution in executions:
            executions_by_lecture[execution.lecture_entry_id].append(execution)

        materials = StudyMaterial.objects.filter(
            lecture_entry_id__in=[lecture.id for lecture in lecture_list], og_code=og_code, isActive=True,
        ).order_by().values("lecture_entry_id").annotate(total=Count("id"))
        material_counts = {row["lecture_entry_id"]: row["total"] for row in materials}
        result = []

        for lecture in lecture_list:
            slot = slots.get(lecture.timetable_slot_id)
            subject_id = lecture.register_subject_id
            lecture_executions = executions_by_lecture[lecture.id]
            lesson_plan_units = []
            for execution in lecture_executions:
                unit = units.get(execution.lesson_plan_unit_id)
                lesson_plan_units.append({
                    "execution_id": execution.id,
                    "unit_number": unit.unit_number if unit else None,
                    "unit_title": unit.unit_title if unit else "",
                    "topics_covered": execution.topics_covered,
                    "remarks": execution.remarks,
                })

            result.append({
                "lecture_entry_id": lecture.id,
                "faculty_name": lecturers.get(lecture.faculty_id, ""),
                "date": lecture.lecture_date.isoformat(),
                "academic_year_id": lecture.academic_year_id,
                "academic_year_name": academic_years.get(
                    lecture.academic_year_id, ""
                ),
                "course_id": lecture.course_id,
                "course_name": courses.get(lecture.course_id, ""),
                "class_id": lecture.class_id,
                "class_name": classes.get(lecture.class_id, ""),
                "semester_id": lecture.semester_id,
                "semester_name": semesters.get(
                    lecture.semester_id, ""
                ),
                "subject_id": subject_id,
                "subject_name": subjects.get(subject_id, ""),
                "timetable_slot_id": lecture.timetable_slot_id,
                "attendance_available": bool(slot and slot.subject_id and (
                    college_register or (slot.isActive and lecture.faculty_id == faculty_id)
                )),
                "lecture_type": slot.lecture_type if slot else "",
                "period_number": slot.period_number if slot else None,
                "start_time": lecture.start_time or (slot.start_time if slot else None),
                "end_time": lecture.end_time or (slot.end_time if slot else None),
                "room_number": slot.room_number if slot else None,
                "lecture_status": lecture.lecture_status,
                "teaching_method": lecture.teaching_method,
                "remarks": lecture.remarks,
                "material_count": material_counts.get(lecture.id, 0),
                "lesson_plan_count": len({x.lesson_plan_id for x in lecture_executions}),
                "lesson_plan_unit_count": len({x.lesson_plan_unit_id for x in lecture_executions}),
                "lesson_plan_units": lesson_plan_units,
            })

        if page is not None:
            # Your CustomPagination returns the response payload directly.
            response_data = self.get_paginated_response(result)

            if request.headers.get("encrypted") == "1":
                encdata = encrypt_data(
                    json.dumps(
                        convert_decimals_to_float(response_data)
                    )
                )
                return Response(encdata, status=200)

            return Response(response_data, status=200)

        return self._respond(
            request,
            1,
            "Executed lecture entries found successfully.",
            result,
        )












