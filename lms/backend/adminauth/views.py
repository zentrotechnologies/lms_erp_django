from django.shortcuts import render
from rest_framework.response import Response
from rest_framework.generics import GenericAPIView
from .models import *
from .portal import ADMIN_ROLES, is_portal_admin, is_teaching_staff, password_error, person_name
from attendance.models import FacultySalaryRate, LeaveDesignationChange
from attendance.staff_workspace import monthly_salary_field, save_salary_rate, staff_today
from .navigation import available_designations, can_manage_menu_permissions, granted_menu_items
from rest_framework.exceptions import ParseError
from .serializers import *
from lms.settings import *
from django.contrib.auth.hashers import make_password,check_password
from .jwt import *
from helpers.validations import *
from rest_framework import permissions
from urllib.parse import unquote
from master.models import *
from master.serializers import *
from django.core.files.storage import default_storage
from django.http import QueryDict
import re
from usermanagement.models import *
from usermanagement.serializers import *
from course.models import *
from django.db.models import OuterRef, Q, Subquery
from candidate.models import *
from candidate.serializers import *
from django.db import transaction
from helpers.college_scope import current_college, current_scope
from .hr import ORG_HR, is_org_hr, organization_hr_request
from master.models import College, OrganizationCollegeSettings
from course.serializers import *
import json
def sanitize_filename(filename):
    return re.sub(r'[<>:"/\\|?*]', '_', filename)

def save_file(folder_path,uploaded_file,request):              
    os.makedirs(folder_path, exist_ok=True)
    file_path = os.path.join(folder_path, uploaded_file.name)
    with default_storage.open(file_path, 'wb+') as destination:
        for chunk in uploaded_file.chunks():
            destination.write(chunk)
    relative_file_path = os.path.relpath(file_path, settings.MEDIA_ROOT)
    file_url=request.build_absolute_uri(settings.MEDIA_URL + relative_file_path.replace("\\", "/"))
    return file_url


def apply_college_faculty_fields(data, request_data, default_sub_role=None):
    college_fields = [
        "faculty_sub_role",
        "department_id",
        "work_group",
        "work_category",
        "employment_type",
        "official_email",
        "current_status",
        "pf_no",
        "employee_code",
    ]
    for field in college_fields:
        if field in request_data:
            data[field] = request_data.get(field)

    if default_sub_role and not data.get("faculty_sub_role"):
        data["faculty_sub_role"] = default_sub_role

    if data.get("faculty_sub_role") is not None and data.get("faculty_sub_role") != "":
        data["faculty_sub_role"] = str(data["faculty_sub_role"]).upper()



    if request_data.get("department") is not None and not data.get("department_id"):
        data["department_id"] = request_data.get("department")

    return data

def faculty_role_error(data, org, employee=None):
    from .hr import hr_designations
    designation = data.get("designation", getattr(employee, "designation", None))
    if designation and hr_designations(org).filter(pk=designation).exists():
        data["faculty_sub_role"] = "STAFF"
    role = data.get("faculty_sub_role", getattr(employee, "faculty_sub_role", None))
    if role not in (None, "", "TEACHER", "HOD", "STAFF"):
        return "Select a valid faculty role."
    if role != "HOD":
        return None
    try:
        department_id = int(data.get("department_id", getattr(employee, "department_id", None)) or 0)
    except (ValueError, TypeError):
        department_id = 0
    if not 0 < department_id <= 2**63 - 1 or not Department.objects.filter(
        pk=department_id, og_code=org, isActive=True, status=True,
    ).exists():
        return "Assign an active department to the Head of Department."
    return None


#super admin
class AddAdmin(GenericAPIView):
    def post(self,request): 
        data = {}
        data['name'] = request.POST.get('name')
        data['mobilenumber'] = request.POST.get('mobilenumber')
        data['password'] = make_password(request.POST.get('password'))
        data['email'] = str(request.POST.get('email')).lower()
        data['status'] = True
        data['source'] = 'admin'
        data['user_type'] = 1
        data['role']=1
        data['og_code'] = 'SUPER'
        
        email_object = UserAdmin.objects.filter(isActive=True,email=data['email']).first()
        number_object = UserAdmin.objects.filter(isActive=True,mobilenumber=data['mobilenumber']).first()
        if email_object is not None:
            response_={
                "n": 0,                    
                "msg": 'Email already exists',
                "data":[],                  
            }
            return Response(response_,status=200)
        
        if number_object is not None:
            response_={
                        "n": 0,                    
                        "msg": 'Mobile number already exists',
                        "data":[],                  
                    }
            return Response(response_,status=200)
        
        serializer = UserAdminSerializer(data=data)
        if serializer.is_valid():
            serializer.save()
            response_={
                "n": 1,
                "msg": 'Admin registered successfully',
                "data":serializer.data                        
            }
            return Response(response_,status=200)
        else:
            print("error",serializer.errors)
            response_={
                        "n": 0,
                        "msg": 'Admin not registered',
                        "data":[]                     
                    }
            return Response(response_,status=200)
            


# ==============================================================================================================
# Authentication
# ==============================================================================================================
class UserLogin(GenericAPIView):
    @transaction.atomic
    def post(self,request):
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
            
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        username = request_data.get('username')
        password = request_data.get('password')
        role = request_data.get('role')
        if role is None or role == "":
            response_={
                "n": 0,                    
                "msg": 'Role is required',
                "data":[],                  
            }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)

            
        if username is None or username == "":
            response_={
                "n": 0,                    
                "msg": 'Username is required',
                "data":[],                  
            }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
            
        if password is None or password == "":
            response_={
                "n": 0,                    
                "msg": 'Password is required',
                "data":[],                  
            }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)


        from .hr import is_hr
        hr_login = request_data.get("account_type") == "HR"
        role_obj=MainRoles.objects.filter(id=role).first()
        if role_obj is None:
            response_={
                "n": 0,                    
                "msg": 'Role is not valid',
                "data":[],                  
            }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)


        if role_obj.id == 6:
            students = list(Candidate.objects.select_for_update().filter(isActive=True).filter(Q(username=username) | Q(email=username)).order_by("id")[:2])
            user_object = students[0] if len(students) == 1 else None
        elif role_obj.id == 7:
            user_object=Parent.objects.filter(isActive=True).filter(Q(username=username) | Q(email=username)).first()
        else:
            login_roles = ADMIN_ROLES if role_obj.id in ADMIN_ROLES else (role_obj.id,)
            users = list(UserAdmin.objects.filter(
                isActive=True, deactivate=False, role__in=login_roles,
            ).filter(Q(username=username) | Q(email=username))[:2])
            user_object = users[0] if len(users) == 1 else None

        if user_object is None or (hr_login and (role_obj.id != 5 or not is_hr(user_object))):
            response_={
                "n": 0,
                "msg": 'User not found',
                "data":[],                  
            }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        else:
            designation_name='NA'
            if role_obj.id == 6:
                designation_name="Student"
            elif role_obj.id == 7:
                user_ser = ParentSerializer(user_object)
                designation_name="Parent"
            elif user_object.role == 5:
                user_ser = CustomUserAdminSerializer(user_object)
                designation_name=user_ser.data['designation_name']
            else:
                designation_name="Admin"
                user_ser = UserAdminSerializer(user_object)


            check_user_password = check_password(password,user_object.password)
            if check_user_password == True:
                token_model = CandidateToken if role_obj.id == 6 else UserAdminToken
                token_model.objects.filter(user_id=user_object.id).update(isActive=False)
                user_token = token_model.objects.create(user_id=user_object.id, authToken=user_object.token)

                password_required = role_obj.id == 6 and user_object.must_change_password
                menu_items = [] if password_required else granted_menu_items(user_object)


                if role_obj.id == 6:
                    user_data = {
                        'id': str(user_object.id), 'role': 6, 'name': person_name(user_object),
                        'username': user_object.username, 'email': user_object.email,
                        'must_change_password': password_required,
                        'college_name': College.objects.filter(pk=user_object.college_id, og_code=user_object.og_code, isActive=True).values_list('college_name', flat=True).first()
                            if user_object.college_id and user_object.college_id.isascii() and user_object.college_id.isdecimal() else None,
                    }
                else:
                    user_data = user_ser.data
                    user_data.pop("password", None)
                    user_data['is_hr'] = is_hr(user_object)
                    user_data['organization_hr'] = is_org_hr(user_object)
                    user_data['is_teaching'] = is_teaching_staff(user_object)
                    user_data['multi_college'] = OrganizationCollegeSettings.objects.filter(pk=user_object.og_code, enabled=True).exists()
                    if user_data['multi_college'] and user_object.college_id and user_object.college_id.isascii() and user_object.college_id.isdecimal():
                        user_data['college_name'] = College.objects.filter(pk=user_object.college_id, og_code=user_object.og_code, isActive=True).values_list('college_name', flat=True).first()
                college_id = str(user_object.college_id or "")
                if college_id.isascii() and college_id.isdecimal() and len(college_id) <= 18:
                    branding = College.objects.filter(
                        pk=int(college_id), og_code=user_object.og_code, isActive=True, status=True,
                    ).values("college_name", "university_name", "address").first()
                    if branding:
                        user_data["college_name"] = branding["college_name"]
                        user_data["college_subtitle"] = branding["university_name"] or branding["address"]
                user_data['designation_name']=designation_name

                response_={
                        "n": 1,                    
                        "msg": 'User logged in successfully',
                        "token":user_token.authToken,
                        'menuItems':menu_items,
                        "data":user_data,   
                        
                                 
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
                        "msg": 'Incorrect password',
                        "data":[],                  
                    }
                if encryped_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
                 
class UserLogout(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def post(self,request): 
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
            
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        token = request_data.get('token')
        if token is not None and token !="":
            admintokenobj = UserAdminToken.objects.filter(authToken=token,isActive=True).first()
            if admintokenobj is not None:
                admintokenobj.isActive = False
                admintokenobj.save()
                response_={
                    "n": 1,
                    "msg": 'Logout Successful!',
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
                    "msg": 'token not found',
                    "data":[],                  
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
                "msg": 'token required',
                "data":[],                  
            }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)



# ==============================================================================================================
# Organization 
# ==============================================================================================================
#Organisation

def OrganisationUniqueCode(ogname):
    og = [s[0].upper() for s in ogname.split()]
    ogJoin = "".join(og)
    firstog = ogJoin + "001"
    ogobject = UserAdmin.objects.filter(isActive=True,is_organisation=True).order_by('-createdAt').first()
    if ogobject is None:
        ogcode = firstog
        return ogcode
    else:
        stripog = ogobject.og_code
        increementog = int(stripog[3:]) + 1
        placeog = "%03d" % (increementog)
        newogcode = ogJoin + str(placeog)
        return newogcode

class AddOrganisation(GenericAPIView):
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
        data['name'] = request_data.get('name')
        data['mobilenumber'] = request_data.get('mobilenumber')
        data['password'] = make_password(request_data.get('password'))
        data['email'] = str(request_data.get('email')).lower()
        data['is_organisation'] = True
        data['status'] = True
        data['source'] = 'admin'
        data['user_type'] = 2
        data['og_code'] = OrganisationUniqueCode(data['name'])
        data['createdBy'] = str(request.user.id)

        
        email_object = UserAdmin.objects.filter(isActive=True,email=data['email']).first()
        number_object = UserAdmin.objects.filter(isActive=True,mobilenumber=data['mobilenumber']).first()
        if email_object is not None:
            response_={
                        "n": 0,                    
                        "msg": 'Email already exists',
                        "data":[],                  
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        
        if number_object is not None:
            response_={
                        "n": 0,                    
                        "msg": 'Mobile number already exists',
                        "data":[],                  
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
            
        serializer = UserAdminSerializer(data=data)
        if serializer.is_valid():
            serializer.save()

            role_obj=UsereRole.objects.create(name='Admin',member_type=2,og_code=data['og_code'],member_of=serializer.data['id'])
            data['role_id']=role_obj.id
            user_bj=UserAdmin.objects.filter(id=serializer.data['id']).update(role=role_obj.id)

            serobj = MenuDetails.objects.filter(isActive=True,user_type__icontains = [2]).order_by('sort_order')
            serializer2 = MenuDetailsSerializer(serobj,many=True)
            for i in serializer2.data:
                Permissions.objects.create(
                        role_id =  data['role_id'],
                        menu_id = i['id']
                    )






            response_={
                        "n": 1,
                        "msg": 'Organisation registered successfully',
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
                        "msg": 'Organisation not registered',
                        "data":[]                     
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
            



# ==============================================================================================================
# College
# ==============================================================================================================
class AddCollege(GenericAPIView):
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

        userid = request.user.id
        
        adminobj = UserAdmin.objects.filter(id=userid).first()
        if adminobj is not None:
            if adminobj.member_of is None :
                data['og_code'] = str(adminobj.og_code)
            else:
                data['og_code'] = str(adminobj.og_code)

        data['name'] = request_data.get('name')
        data['mobilenumber'] = request_data.get('mobilenumber')
        data['password'] = make_password(request_data.get('password'))
        data['email'] = str(request_data.get('email')).lower()
        data['source'] = request_data.get('source')
        data['user_type'] = 3
        data['is_parent_college']=True
        if request_data.get('no_of_classroom') is not None and request_data.get('no_of_classroom') !='':
            data['no_of_classroom'] = request_data.get('no_of_classroom')




        data['address_line_one'] = request_data.get('address_line_one')
        data['address_line_two'] = request_data.get('address_line_two')
        data['country'] = request_data.get('country')
        data['state'] = request_data.get('state')
        data['city'] = request_data.get('city')
        data['pincode'] = request_data.get('pincode')
        data['alternate_mobilenumber'] = request_data.get('alternate_mobilenumber') or None
        data['createdBy'] = str(request.user.id)

        # data['parent_college'] = ''
        data['og_code'] = str(request.user.og_code)

        
        
        email_object = UserAdmin.objects.filter(isActive=True,email=data['email']).first()
        number_object = UserAdmin.objects.filter(isActive=True,mobilenumber=data['mobilenumber']).first()
        if email_object is not None:
            response_={
                        "n": 0,                    
                        "msg": 'Email already exists',
                        "data":[],                  
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        
        if number_object is not None:
            response_={
                        "n": 0,                    
                        "msg": 'Mobile number already exists',
                        "data":[],                  
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        
        serializer = UserAdminSerializer(data=data)
        if serializer.is_valid():
            serializer.save()
            courses=request_data.get('courses')
            if courses is not None and courses != '':
                for course in courses:
                    already_exist_obj=CollegeCourses.objects.filter(course_id=course,college_id=serializer.data['id'],isActive=True,og_code=str(request.user.og_code)).first()
                    if already_exist_obj is None:
                        CollegeCourses.objects.create(course_id=course,college_id=serializer.data['id'],isActive=True,og_code=str(request.user.og_code),)

            menu_user_type = "3"
            role_obj=UsereRole.objects.create(name='Admin',member_type=3,og_code=data['og_code'],member_of=serializer.data['id'])
            data['role_id']=role_obj.id
            user_bj=UserAdmin.objects.filter(id=serializer.data['id']).update(role=role_obj.id)
            serobj = MenuDetails.objects.filter(isActive=True,user_type__icontains = menu_user_type).order_by('sort_order')
            serializer2 = MenuDetailsSerializer(serobj,many=True)
            for i in serializer2.data:
                Permissions.objects.create(
                        role_id =  data['role_id'],
                        menu_id = i['id']
                    )

            response_={
                        "n": 1,
                        "msg": 'College added successfully',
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
                        "msg": 'College not registered',
                        "data":[]                     
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
class UpdateCollege(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def post(self,request): 
        
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
            
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        updated_of_user_id =request_data.get('id')
        if updated_of_user_id is None or updated_of_user_id == "":
            response_={
                        "n": 0,                    
                        "msg": 'User id is required',
                        "data":[],                  
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
            
        user_object = UserAdmin.objects.filter(id=updated_of_user_id).first()
        if user_object is None:
            response_={
                        "n": 0,                    
                        "msg": 'College not Found',
                        "data":[],                  
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
            
        data = {}

 
        data['name'] = request_data.get('name')
        data['mobilenumber'] = request_data.get('mobilenumber')   
        data['email'] = str(request_data.get('email')).lower()
        data['source'] = request_data.get('source')
        if request_data.get('no_of_classroom') is not None and request_data.get('no_of_classroom') !='':
            data['no_of_classroom'] = request_data.get('no_of_classroom')


        data['address_line_one'] = request_data.get('address_line_one')
        data['address_line_two'] = request_data.get('address_line_two')
        data['country'] = request_data.get('country')
        data['state'] = request_data.get('state')
        data['city'] = request_data.get('city')
        data['pincode'] = request_data.get('pincode')
        data['alternate_mobilenumber'] = request_data.get('alternate_mobilenumber') or None
        data['updatedBy'] = str(request.user.id)
        data['updatedAt'] = timezone.now()
        
        authority_list = request_data.get('authority_list')
        email_object = UserAdmin.objects.filter(isActive=True,email=data['email']).exclude(id=updated_of_user_id).first()
        number_object = UserAdmin.objects.filter(isActive=True,mobilenumber=data['mobilenumber']).exclude(id=updated_of_user_id).first()
        if email_object is not None:
            response_={
                        "n": 0,                    
                        "msg": 'Email already exists',
                        "data":[],                  
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        if number_object is not None:
            response_={
                        "n": 0,                    
                        "msg": 'Mobile number already exists',
                        "data":[],                  
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        
        serializer = UserAdminSerializer(user_object,data=data,partial=True)
        if serializer.is_valid():
            serializer.save()
            courses=request_data.get('courses')
            if courses is not None:
                CollegeCourses.objects.filter(college_id=serializer.data['id'],og_code=str(request.user.og_code)).update(isActive=False)
                for course in courses:
                    already_exist_obj=CollegeCourses.objects.filter(course_id=course,college_id=serializer.data['id'],og_code=str(request.user.og_code),).first()
                    if already_exist_obj is None:
                        CollegeCourses.objects.create(course_id=course,college_id=serializer.data['id'],isActive=True,og_code=str(request.user.og_code))
                    else:
                        CollegeCourses.objects.filter(course_id=course,college_id=serializer.data['id'],og_code=str(request.user.og_code)).update(isActive=True)




            response_={
                        "n": 1,
                        "msg": 'College updated successfully',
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
                        "msg": 'College not updated',
                        "data":[]                     
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
class DeleteCollege(GenericAPIView):
    
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self,request): 
        
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
            
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        updated_of_user_id =request_data.get('id')
        if updated_of_user_id is None or updated_of_user_id == "":
            response_={
                        "n": 0,                    
                        "msg": 'User id is required',
                        "data":[],                  
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
            
        user_object = UserAdmin.objects.filter(id=updated_of_user_id,isActive=True).first()
        if user_object is None:
            response_={
                        "n": 0,                    
                        "msg": 'College not Found',
                        "data":[],                  
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
            
        data = {}

 

        data['updatedBy'] = str(request.user.id)
        data['updatedAt'] = timezone.now()
        data['isActive'] = False
        
        
        serializer = UserAdminSerializer(user_object,data=data,partial=True)
        if serializer.is_valid():
            serializer.save()
            response_={
                        "n": 1,
                        "msg": 'College deleted successfully',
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
                        "msg": 'College not deleted',
                        "data":[]                     
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
class CollegeList(GenericAPIView):
    
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def get(self,request): 
        
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
        og_code=str(request.user.og_code)    
        useradminobject = UserAdmin.objects.filter(isActive=True,user_type=3,og_code=og_code,is_member=False).order_by('-createdAt')
        user_admin_ser = UserAdminSerializer(useradminobject,many=True)
        for i in user_admin_ser.data:
            country_object = Country.objects.filter(id=i['country']).first()
            if country_object is not None:
                i['country_name'] = country_object.name
            else:
                i['country_name'] = ""
        
        response_={
                    "n": 1,
                    "msg": 'College fetched successfully',
                    "data":user_admin_ser.data                        
                }
        if encryped_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)
class CollegeDetails(GenericAPIView):
    
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self,request): 
        
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
            
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        user_id = request_data.get('id')
        if user_id is None or user_id == "":
            response_={
                    "n": 0,
                    "msg": 'User id not found',
                    "data":[]                        
                }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        user_object = UserAdmin.objects.filter(id=user_id).first()
        if user_object is None:
            response_={
                    "n": 0,
                    "msg": 'User not found',
                    "data":[]                        
                }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
            
        serializer = UserAdminSerializer(user_object)
        serializer_data = serializer.data

        user_doc_object = UserDocuments.objects.filter(isActive=True,user_id=user_id)
        user_doc_ser = UserDocumentSerializer(user_doc_object,many=True)
        

        documents_required_object = Documents.objects.filter(isActive=True,role=serializer.data['user_type'])
        documents_required_ser = DocumentsSerializer(documents_required_object,many=True)


        for d in documents_required_ser.data:
            doc_object = UserDocuments.objects.filter(isActive=True,user_id=user_id,document_id=d['id']).first()
            if doc_object is not None:
                d['uploaded_proof'] = doc_object.document_url
            else:
                d['uploaded_proof'] = ""
            
        country_name = ""
        state_name = ""
        if serializer.data['country'] is not None and serializer.data['country'] != "":
            country_object = Country.objects.filter(id=serializer.data['country']).first()
            if country_object is not None:
                country_name = country_object.name
            else:
                country_name = ""
        else:
            country_name = ""
        if serializer.data['state'] is not None and serializer.data['state'] != "":
            state_object = State.objects.filter(id=serializer.data['state']).first()
            if state_object is not None:
                state_name = state_object.name
            else:
                state_name = ""
        else:
            state_name = ""

        course_ids = list(CollegeCourses.objects.filter(isActive=True,college_id=user_id,og_code=str(request.user.og_code)).values_list('course_id',flat=True))
        
        
        serializer_data.update({
            "document_data":user_doc_ser.data,
            "proof_data":documents_required_ser.data,
            "state_name":state_name,
            "country_name":country_name,
            "course_ids":course_ids,
        })
        response_={
                    "n": 1,
                    "msg": 'User data fetched successfully',
                    "data":serializer_data                       
                }
        if encryped_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)







# ==============================================================================================================
# Location
# ==============================================================================================================
class SearchCities(GenericAPIView):
    
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    
    def post(self,request):
        
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
            
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        

        cityname = request_data.get("city")
        if cityname != "":
            cityobj = Cities.objects.filter(name__icontains=cityname)[:10]
            cityser = CitiesSerializer(cityobj,many=True)   

        else:
            cityobj = Cities.objects.filter(country=101)
            cityser = CitiesSerializer(cityobj,many=True) 


        for i in cityser.data:
            statename_obj=State.objects.filter(id=i['state_id']).first()
            countryname_obj=Country.objects.filter(id=i['country_id']).first()
            if statename_obj is not None:
                i['statename']=statename_obj.name
            else:
                i['statename']=''

            if countryname_obj is not None:
                i['countryname']=countryname_obj.name
            else:
                i['countryname']=''

        response_={
                    "n": 1,
                    "msg": 'Data fetched successfully',
                    "data":cityser.data                        
                }
        if encryped_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)
class SearchStates(GenericAPIView):
    
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    
    def post(self,request):
        
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
            
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        

        statename = request_data.get("state")
        if statename != "":
            stateobj = State.objects.filter(name__icontains=statename)[:10]
            stateser = StateSerializer(stateobj,many=True)   

        else:
            stateobj = State.objects.filter(country_id=101)
            stateser = StateSerializer(stateobj,many=True) 


        for i in stateser.data:
            countryname_obj=Country.objects.filter(id=i['country_id']).first()
            if countryname_obj is not None:
                i['countryname']=countryname_obj.name
            else:
                i['countryname']=''

        response_={
                    "n": 1,
                    "msg": 'Data fetched successfully',
                    "data":stateser.data                        
                }
        if encryped_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)
class SearchCountry(GenericAPIView):
    
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    
    def post(self,request):
        
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
            
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        

        countryname = request_data.get("country")
        if countryname != "":
            countryobj = Country.objects.filter(name__icontains=countryname)
            countryser = CountrySerializer(countryobj,many=True)   

        else:
            countryobj = Country.objects.filter(isActive=True)
            countryser = CountrySerializer(countryobj,many=True) 


       

        response_={
                    "n": 1,
                    "msg": 'Data fetched successfully',
                    "data":countryser.data                        
                }
        if encryped_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)
       

# ==============================================================================================================
# Faculty
# ==============================================================================================================
def college_employee_admin(request):
    return getattr(request.user, "role", None) == 3


def employee_types():
    # Older imports can omit user_type even when the employee role is set.
    return Q(user_type__in=(5, 1, 3)) | Q(role__in=(3, 5))


def employee_records(request):
    records = UserAdmin.objects.filter(og_code=request.user.og_code, isActive=True)
    if not college_employee_admin(request):
        return records
    college = current_college() or request.user.college_id
    return records.filter(role=5, college_id=college) if college else records.none()


def employee_department_valid(request, data):
    if not (college_employee_admin(request) or current_college()) or not data.get("department_id"):
        return True
    try:
        department_id = int(data["department_id"])
    except (ValueError, TypeError):
        return False
    return 0 < department_id <= 2**63 - 1 and Department.objects.filter(
        pk=department_id, og_code=request.user.og_code, isActive=True, status=True,
        college_id=current_college() or request.user.college_id,
    ).exists()


def employee_salary_input(request, request_data, encrypted_header):
    amount = request_data.get("monthly_salary")
    if amount in (None, ""):
        return None, None

    if not is_portal_admin(request.user) or college_employee_admin(request):
        message = "Organization Admin access is required to set monthly salary."
    else:
        try:
            return monthly_salary_field().run_validation(amount), None
        except serializers.ValidationError as error:
            message = f"Monthly salary: {error.detail[0]}"

    response = {"n": 0, "msg": message, "data": []}
    if encrypted_header == "1":
        return None, Response(encrypt_data(json.dumps(response)))
    return None, Response(response)


class AddFaculty(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    
    def post(self,request):
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
            
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        org_hr = organization_hr_request(request, request_data)
        if current_scope() and not current_college() and not org_hr:
            return Response({"n": 0, "msg": "Select the employee’s college in Employee List before saving."}, status=400)
        salary, salary_error = employee_salary_input(request, request_data, encryped_header)
        if salary_error is not None:
            return salary_error
        
        data={}
        data['first_name'] = request_data.get("first_name")
        data['middle_name'] = request_data.get("middle_name")
        data['last_name'] = request_data.get("last_name")
        data['name']=str(data['first_name']) +' '+str(data['last_name'])
        data['email'] = request_data.get('email')    
        data['official_email'] = request_data.get('email')    
        data['source'] = 'admin'    
        data['mobilenumber'] = request_data.get('mobilenumber')    
        data['designation'] = request_data.get('designation')    
        data['dob'] = request_data.get("dob")
        data['marital_status'] = request_data.get("marital_status")
        data['gender'] = request_data.get("gender")
        data['blood_group'] = request_data.get("blood_group")
        data['address_line_one'] = request_data.get('address_line_one')
        data['address_line_two'] = request_data.get('address_line_two')
        data['country'] = request_data.get('country')
        data['state'] = request_data.get('state')
        data['city'] = request_data.get('city')
        data['pincode'] = request_data.get('pincode')
        data['is_member'] = True
        data['employee_code'] = request_data.get('employee_code')
        data['work_group'] = request_data.get("work_group")
        data['department_id'] = request_data.get("department_id")
        data['work_category'] = request_data.get("work_category")
        data['joining_date'] = request_data.get("joining_date")
        data['employment_type'] = request_data.get("employment_type")
        data['pf_no'] = request_data.get("pf_no")
        data['pan_number'] = request_data.get("pan_number")
        data['adhar_number'] = request_data.get("adhar_number")
        data['bank_name'] = request_data.get("bank_name")
        data['account_number'] = request_data.get("account_number")
        data['years_of_experience'] = request_data.get("years_of_experience")
        data['previous_institute'] = request_data.get("previous_institute")
        data['teaching_experience'] = request_data.get("teaching_experience")
        data['specialization'] = request_data.get("specialization") #json.loads
        data['languages'] = request_data.get("languages")
        data['alternate_mobilenumber'] = request_data.get('alternate_mobilenumber') or None 

        data = apply_college_faculty_fields(data, request_data, getattr(self, "default_faculty_sub_role", None))
        if data['designation'] is not None and data['designation'] !='':
            designation_obj=Designation.objects.filter(id=data['designation'],og_code=str(request.user.og_code),is_active=True).first()
            if designation_obj is not None:
                if not data.get("faculty_sub_role") and str(designation_obj.role_code).upper() == "HOD":
                    data["faculty_sub_role"] = "HOD"

                    
        data['user_type'] = 5
        data['role'] = 5
        data['og_code'] = str(request.user.og_code)
        college = current_college() or (request.user.college_id if college_employee_admin(request) else str(request.user.id))
        if not college:
            return Response({"n": 0, "msg": "Your account needs a college assignment."}, status=403)
        data["college_id"] = college
        if org_hr:
            data.update(role_code=ORG_HR, college_id=None, department_id=None, faculty_sub_role="STAFF")
        if not employee_department_valid(request, data):
            return Response({"n": 0, "msg": "Select a department in your own college."}, status=400)
        data['createdBy'] = str(request.user.id)
        initial_password = request_data.get("new_password")
        from .hr import hr_designations
        if data.get("designation") and hr_designations(request.user.og_code).filter(pk=data["designation"]).exists():
            if not initial_password:
                return Response({"n": 0, "msg": "Set an initial password for the HR account."})
        if initial_password and not is_portal_admin(request.user):
            return Response({"n": 0, "msg": "Administrator access is required to set an employee password."}, status=403)
        if initial_password and (not isinstance(initial_password, str) or not 8 <= len(initial_password) <= 128 or
                                 password_error(initial_password, UserAdmin(**{key: data[key] for key in ("email", "first_name", "last_name")}))):
            return Response({"n": 0, "msg": "Choose a stronger employee password of 8–128 characters."})
        data['password'] = make_password(initial_password or 'Default@123')
        userid = request.user.id
        
        adminobj = UserAdmin.objects.filter(id=userid).first()
        if adminobj is not None:
            if adminobj.member_of is None :
                data['parent_college'] = str(adminobj.id)
            else:
                data['parent_college'] = str(adminobj.member_of)
                


        if error := faculty_role_error(data, request.user.og_code):
            response = {"n": 0, "msg": error, "data": []}
            return Response(encrypt_data(json.dumps(response)) if encryped_header == "1" else response)

        serializer = UserAdminSerializer(data=data)
        if serializer.is_valid():
            with transaction.atomic():
                employee = serializer.save()
                if salary is not None:
                    save_salary_rate(employee, staff_today().replace(day=1), salary, request.user)

            response_={
                        "n": 1,
                        "msg": 'Faculty added successfully',
                        "data":{key: value for key, value in serializer.data.items() if key not in ("password", "token")}
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        else:
            print("error",serializer.errors)
            first_key, first_value = next(iter(serializer.errors.items()))
            response_={
                        "n": 0,
                        "msg": first_key+' : '+ first_value[0],
                        "data":[]                     
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)

class FacultyList(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def get(self,request):
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
        og_code = str(request.user.og_code)
        

        facultyobj = employee_records(request).filter(employee_types()).order_by("-id")
        if current_college():
            facultyobj = facultyobj.filter(college_id=current_college())

        
        faculty_sub_role = getattr(self, "faculty_sub_role", None) or request.GET.get("faculty_sub_role")
        if faculty_sub_role is not None and faculty_sub_role != "":
            facultyobj = facultyobj.filter(faculty_sub_role=str(faculty_sub_role).upper())

        
        include_salary = (
            request.query_params.get("include_salary") == "1"
            and is_portal_admin(request.user) and not college_employee_admin(request)
        )
        if include_salary:
            current_rate = FacultySalaryRate.objects.filter(
                faculty_id=OuterRef("pk"), og_code=og_code, isActive=True,
                effective_month__lte=staff_today().replace(day=1),
            ).order_by("-effective_month").values("monthly_amount")[:1]
            facultyobj = facultyobj.annotate(current_monthly_salary=Subquery(current_rate))

        facultyser = UserAdminSerializer(facultyobj,many=True)
        faculty_data = facultyser.data
        for record in faculty_data:
            record.pop("password", None)
            record["organization_hr"] = record.get("role_code") == ORG_HR
            record.pop("token", None)
        if include_salary:
            for employee, record in zip(facultyobj, faculty_data):
                salary = employee.current_monthly_salary
                record["monthly_salary"] = str(salary) if salary is not None else None
        for field, model in (("country", Country), ("state", State), ("city", Cities)):
            location_ids = {employee[field] for employee in faculty_data if employee[field] is not None}
            names = dict(model.objects.filter(pk__in=location_ids).values_list("pk", "name"))
            for employee in faculty_data:
                employee[f"{field}_name"] = names.get(employee[field], "")

        colleges = {str(pk): name for pk, name in College.objects.filter(
            og_code=og_code, isActive=True,
        ).values_list("pk", "college_name")}
        departments = dict(Department.objects.filter(
            og_code=og_code, pk__in={row["department_id"] for row in faculty_data if row["department_id"]},
        ).values_list("pk", "department_name"))
        designations = dict(Designation.objects.filter(
            og_code=og_code, pk__in={row["designation"] for row in faculty_data if row["designation"]},
        ).values_list("pk", "role_name"))
        for i in faculty_data:
            i["college_name"] = colleges.get(str(i["college_id"]))
            i["department_name"] = departments.get(i["department_id"], "")
            i["designation_name"] = designations.get(i["designation"], "")

            if i['specialization'] != "" and i['specialization'] is not None:
                i['specialization'] = json.loads(i['specialization'])

            if i['name'] == '' or i['name'] is None:
                i["name"] = " ".join(filter(None, (i["first_name"], i["last_name"]))) or i["username"] or i["email"]


        response_={
                    "n": 1,
                    "msg": 'Faculty list found successfully',
                    "data":faculty_data
                }
        if encryped_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)
        
    def post(self,request):
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
            
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        facultyid = request_data.get('facultyid') or request_data.get('id')
        if facultyid is not None and facultyid != "":
            facultyobj = employee_records(request).filter(pk=facultyid).first()
            if facultyobj is not None: 
                serializer = UserAdminSerializer(facultyobj)
                response_={
                    "n": 1,
                    'msg':'Faculty Details Found.',
                    'data':{key: value for key, value in serializer.data.items() if key not in ('password', 'token')}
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
                    'msg':'Faculty not FOund.',
                    'data':{}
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
                'msg':'Faculty id is required.',
                'data':{}
            }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)

class UpdateFaculty(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    
    def post(self,request):
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
            
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        org_hr = organization_hr_request(request, request_data)
        if current_scope() and not current_college() and not org_hr:
            return Response({"n": 0, "msg": "Select the employee’s college in Employee List before saving."}, status=400)
        salary, salary_error = employee_salary_input(request, request_data, encryped_header)
        if salary_error is not None:
            return salary_error
        
        data={}
        og_code = str(request.user.og_code)
        facultyid =  request_data.get("facultyid")
        
        if facultyid is not None and facultyid !="":
            data['first_name'] = request_data.get("first_name")
            data['middle_name'] = request_data.get("middle_name")
            data['last_name'] = request_data.get("last_name")
            data['name']=str(data['first_name']) +' '+str(data['last_name'])
            data['email'] = request_data.get('email')    
            data['official_email'] = request_data.get('email')    
            data['mobilenumber'] = request_data.get('mobilenumber')    
            data['designation'] = request_data.get('designation')    
            data['dob'] = request_data.get("dob")
            data['marital_status'] = request_data.get("marital_status")
            data['gender'] = request_data.get("gender")
            data['blood_group'] = request_data.get("blood_group")
            data['address_line_one'] = request_data.get('address_line_one')
            data['address_line_two'] = request_data.get('address_line_two')
            data['country'] = request_data.get('country')
            data['state'] = request_data.get('state')
            data['city'] = request_data.get('city')
            data['pincode'] = request_data.get('pincode')
            data['employee_code'] = request_data.get('employee_code')

            data['work_group'] = request_data.get("work_group")
            data['department_id'] = request_data.get("department_id")
            data['work_category'] = request_data.get("work_category")
            data['joining_date'] = request_data.get("joining_date")

            data['employment_type'] = request_data.get("employment_type")
            data['pf_no'] = request_data.get("pf_no")
            data['pan_number'] = request_data.get("pan_number")
            data['adhar_number'] = request_data.get("adhar_number")
            data['bank_name'] = request_data.get("bank_name")
            data['account_number'] = request_data.get("account_number")

            
            data['years_of_experience'] = request_data.get("years_of_experience")
            data['previous_institute'] = request_data.get("previous_institute")
            data['teaching_experience'] = request_data.get("teaching_experience")
            data['specialization'] = request_data.get("specialization") #json.loads
            data['languages'] = request_data.get("languages")
            data['alternate_mobilenumber'] = request_data.get('alternate_mobilenumber') or None 
            data = apply_college_faculty_fields(data, request_data)
            if org_hr:
                data.update(role_code=ORG_HR, college_id=None, department_id=None, faculty_sub_role="STAFF")
            if not employee_department_valid(request, data):
                return Response({"n": 0, "msg": "Select a department in your own college."}, status=400)
            email_object = UserAdmin.objects.filter(isActive=True,email=data['email']).exclude(id=facultyid).first()
            if email_object is not None:
                response_={
                            "n": 0,                    
                            "msg": 'Email already exists',
                            "data":[],                  
                        }
                if encryped_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)
            number_object = UserAdmin.objects.filter(isActive=True,mobilenumber=data['mobilenumber']).exclude(id=facultyid).first()

            if number_object is not None:
                print("num",number_object)
                response_={
                            "n": 0,                    
                            "msg": 'Mobile number already exists',
                            "data":[],                  
                        }
                
                if encryped_header == "1" :
                    data_to_serialize = convert_decimals_to_float(response_)
                    encdata = encrypt_data(json.dumps(data_to_serialize))
                    return Response(encdata,status=200)
                else:
                    return Response(response_,status=200)

            facultyobj = employee_records(request).filter(employee_types(), pk=facultyid).first()
            if facultyobj is not None: 
                from .hr import hr_designations, is_hr
                if org_hr and not is_hr(facultyobj):
                    return Response({"n": 0, "msg": "Only an existing HR employee can be promoted to organization HR."})
                if facultyobj.role_code == ORG_HR and not org_hr:
                    return Response({"n": 0, "msg": "Keep organization HR accounts in the all-colleges workspace."})
                assigning_hr = data.get("designation") and hr_designations(og_code).filter(pk=data["designation"]).exists()
                if (assigning_hr or is_hr(facultyobj)) and not is_portal_admin(request.user):
                    return Response({"n": 0, "msg": "Administrator access is required to manage HR accounts."}, status=403)
                if not data.get("faculty_sub_role") and data["designation"]:
                    designation = Designation.objects.filter(
                        pk=data["designation"], og_code=og_code, is_active=True,
                    ).first()
                    if designation and str(designation.role_code).upper() == "HOD":
                        data["faculty_sub_role"] = "HOD"
                    elif designation and facultyobj.faculty_sub_role == "HOD" and designation.pk != facultyobj.designation:
                        data["faculty_sub_role"] = None

                if error := faculty_role_error(data, og_code, facultyobj):
                    response = {"n": 0, "msg": error, "data": []}
                    return Response(encrypt_data(json.dumps(response)) if encryped_header == "1" else response)

                new_password = request_data.get("new_password")
                if new_password:
                    if not is_portal_admin(request.user):
                        return Response({"n": 0, "msg": "Administrator access is required to reset an employee password."}, status=403)
                    if not isinstance(new_password, str) or not 8 <= len(new_password) <= 128 or password_error(new_password, facultyobj):
                        message = {"n": 0, "msg": "Choose a stronger employee password of 8–128 characters."}
                        return Response(encrypt_data(json.dumps(message)) if encryped_header == "1" else message)
                    data["password"] = make_password(new_password)

                serializer = UserAdminSerializer(facultyobj,data=data,partial=True)
                if serializer.is_valid():
                    with transaction.atomic():
                        previous_designation = UserAdmin.objects.select_for_update().get(pk=facultyobj.pk).designation
                        employee = serializer.save()
                        if org_hr or new_password or employee.designation != previous_designation:
                            UserAdminToken.objects.filter(user_id=str(employee.pk), isActive=True).update(isActive=False)
                        if not org_hr and employee.designation != previous_designation:
                            LeaveDesignationChange.objects.create(
                                employee_id=employee.pk, previous_designation_id=previous_designation,
                                effective_date=staff_today(), og_code=employee.og_code, createdBy=str(request.user.id),
                            )
                        if salary is not None:
                            save_salary_rate(employee, staff_today().replace(day=1), salary, request.user)
                    response_={
                                "n": 1,
                                "msg": 'Faculty updated successfully',
                                "data":{key: value for key, value in serializer.data.items() if key not in ("password", "token")}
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
                                "msg": 'Faculty not updated',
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
                                "msg": 'Faculty not found',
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
                            "msg": 'Faculty id required',
                            "data":[]                     
                        }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)

class DeleteFaculty(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def post(self,request):
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
            
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        facultyid =  request_data.get("facultyid")
        if facultyid is not None and facultyid !="":
            facultyobj = employee_records(request).filter(pk=facultyid).first()
            if facultyobj is not None:
                facultyobj.isActive = False
                facultyobj.save()
                response_={
                    "n": 1,
                    'msg':'Faculty Deleted Successfully.',
                    'data':{}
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
                    'msg':'Faculty not found.',
                    'data':{}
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
                'msg':'Faculty id is required.',
                'data':{}
            }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        
        

# ==============================================================================================================
# Roles & Permissions
# ==============================================================================================================
class MainRoleList(GenericAPIView):
    
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    
    def get(self,request):
        
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')

        main_role_object = MainRoles.objects.all()
        ser = MainRolesSerializer(main_role_object,many=True) 


        response_={
                    "n": 1,
                    "msg": 'Data fetched successfully',
                    "data":ser.data                        
                }
        if encryped_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)
class MenuDetailList(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def get(self,request):
        if not can_manage_menu_permissions(request.user):
            return Response({"n": 0, "msg": "Designation Permissions access required."}, status=403)
        serobj = MenuDetails.objects.filter(isActive=True).order_by('sort_order', 'id')
        serializer = MenuDetailsSerializer(serobj,many=True)
        response_={
            "n": 1,
            'msg':'Menu data found successfully',
            'data':serializer.data
        }
        return Response(response_,status=200)
class AddPermission(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self, request):
        if not can_manage_menu_permissions(request.user):
            return Response({"n": 0, "msg": "Designation Permissions access required."}, status=403)
        encrypted_header = request.headers.get("encrypted", "")

        def api_response(n, msg, data=None):
            response_data = {
                "n": n,
                "msg": msg,
                "data": {} if data is None else data,
            }

            if encrypted_header == "1":
                response_data = encrypt_data(
                    json.dumps(convert_decimals_to_float(response_data))
                )

            return Response(response_data, status=200)

        # Keep your existing helper for encrypted requests.
        # For normal requests, let DRF parse JSON/form data directly.
        if encrypted_header == "1":
            request_data, error_response = handle_request_body(request)

            if error_response is not None:
                return error_response
        else:
            try:
                request_data = request.data
            except ParseError:
                return api_response(0, "Invalid JSON request body.")

        # Handle the exact malformed QueryDict shown in your log:
        # QueryDict: {'{"role_id": "1", "menu_id": [1,2,3]}': ['']}
        if hasattr(request_data, "getlist") and len(request_data) == 1:
            only_key = next(iter(request_data))

            if only_key.strip().startswith("{"):
                try:
                    request_data = json.loads(only_key)
                except (json.JSONDecodeError, TypeError):
                    return api_response(0, "Invalid JSON request body.")

        if not isinstance(request_data, dict):
            return api_response(0, "Request body must be a JSON object or form data.")

        role_id = request_data.get("role_id")

        if role_id is None or str(role_id).strip() == "":
            return api_response(0, "Please select role.")

        def positive_integer(value):
            if isinstance(value, bool):
                raise ValueError

            if not isinstance(value, (int, str)):
                raise ValueError

            result = int(value)

            if result <= 0:
                raise ValueError

            return result

        try:
            role_id = positive_integer(role_id)
        except (TypeError, ValueError):
            return api_response(0, "role_id must be a valid positive integer.")

        # Require menu_id explicitly to avoid accidentally clearing permissions.
        # An explicit empty list will remove all permissions for the role.
        if "menu_id" not in request_data:
            return api_response(
                0,
                "Please provide menu_id. Use an empty list to remove all permissions."
            )

        if hasattr(request_data, "getlist"):
            menu_ids = request_data.getlist("menu_id")

            # Also support a JSON array string submitted through form data.
            if (
                len(menu_ids) == 1
                and isinstance(menu_ids[0], str)
                and menu_ids[0].strip().startswith("[")
            ):
                try:
                    menu_ids = json.loads(menu_ids[0])
                except json.JSONDecodeError:
                    return api_response(0, "menu_id must be a valid JSON list.")
        else:
            menu_ids = request_data.get("menu_id")

        if not isinstance(menu_ids, list):
            return api_response(0, "menu_id must be a list of integers.")

        try:
            menu_ids = list(
                dict.fromkeys(positive_integer(value) for value in menu_ids)
            )
        except (TypeError, ValueError):
            return api_response(
                0,
                "menu_id must contain valid positive integers."
            )

        with transaction.atomic():
            designation = available_designations(request.user).select_for_update().filter(id=role_id).first()
            if designation is None:
                return api_response(0, "Designation not found in your college.")
            menus = list(MenuDetails.objects.filter(id__in=menu_ids, isActive=True))
            if len(menus) != len(menu_ids):
                return api_response(0, "One or more selected menus are unavailable.")
            from adminauth.access_policy import menu_available_to_designation
            from helpers.college_scope import current_scope

            code = (designation.role_code or "").upper()
            if current_scope() and any(not menu_available_to_designation(menu.menu_path, code) for menu in menus):
                return api_response(0, "One or more menus are outside the selected permission group's access.")
            previous = Permissions.objects.filter(role_id=designation.id)
            existing_ids = set(previous.filter(menu_id__in=menu_ids).values_list("menu_id", flat=True))
            previous.exclude(menu_id__in=menu_ids).update(isActive=False)
            previous.filter(menu_id__in=existing_ids).update(isActive=True)
            Permissions.objects.bulk_create([
                Permissions(role_id=designation.id, menu_id=menu_id)
                for menu_id in menu_ids if menu_id not in existing_ids
            ])

        return api_response(
            1,
            "Permissions Added Successfully.",
            {
                "role_id": role_id,
                "menu_id": menu_ids,
            }
        )
class GetPermission(GenericAPIView):
    authentication_classes = [UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self,request):
        if not can_manage_menu_permissions(request.user):
            return Response({"n": 0, "msg": "Designation Permissions access required."}, status=403)
        role_id = str(request.data.get("roleid", ""))
        if not role_id.isascii() or not role_id.isdigit() or len(role_id) > 10:
            return Response({"n": 0, "msg": "Select a valid designation."}, status=400)
        designation = available_designations(request.user).filter(id=role_id).first()
        if designation is None:
            return Response({"n": 0, "msg": "Designation not found in your college."}, status=404)
        active_menus = MenuDetails.objects.filter(isActive=True)
        grants = Permissions.objects.filter(
            role_id=designation.id, isActive=True, menu_id__in=active_menus.values("id"),
        ).order_by("menu_id")
        data = PermissionsSerializer(grants, many=True).data
        by_id = active_menus.in_bulk({item["menu_id"] for item in data})
        for item in data:
            menu = by_id.get(item["menu_id"])
            if menu:
                item.update(menu_path=menu.menu_path, menu_name=menu.menu_name, parent_id=menu.parent_id, menu_icon=menu.menu_icon)
        from adminauth.access_policy import menu_available_to_designation
        from helpers.college_scope import current_scope

        code = (designation.role_code or "").upper()
        allowed = [item.pk for item in active_menus if menu_available_to_designation(item.menu_path, code)] if current_scope() else None
        return Response({"n": 1, "msg": "Designation permissions loaded.", "data": data, "allowed_menu_ids": allowed})
class GetUserTypePermission(GenericAPIView):
    def post(self,request):
        data = {}
        data['user_type'] = request.data.get('user_type')
        menuobj=MenuDetails.objects.filter(user_type__icontains=str(data['user_type'])).order_by('id')
        if menuobj.exists():
            serializer=MenuDetailsSerializer(menuobj,many=True)
            for i in serializer.data:
                i['menu_id']=i['id']
            response_= {
                    "n": 1,
                    'msg':'Permission found Successfully.',
                    'data':serializer.data
                }
            return Response(response_,status=200)
        else:
            response_={
                "n": 0,
                'msg':'Data not found.',
                'data':{}
            }
            return Response(response_,status=200)
        


# ==============================================================================================================
# User Docs
# ==============================================================================================================
class DeleteUserDocuments(GenericAPIView):
    
    def post(self,request):
        
        user_doc_id = request.data.get('user_doc_id')
        if user_doc_id is not None and user_doc_id != "":
            user_doc_object = UserDocuments.objects.filter(id=user_doc_id).first()
            if user_doc_object is not None:
                user_doc_object.isActive = False
                user_doc_object.updatedAt = timezone.now()
                user_doc_object.save()
                response_={
                    "n": 1,
                    'msg':'Document Deleted Successfully.',
                    'data':[]
                }
                return Response(response_,status=200)
            else:
                response_={
                    "n": 0,
                    'msg':'Document not Deleted.',
                    'data':{}
                }
                return Response(response_,status=200)
        else:
            response_={
                    "n": 0,
                    'msg':'Document id not provided.',
                    'data':{}
                }
            return Response(response_,status=200)
class UploadUserDocument(GenericAPIView):
    
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self,request): 
        
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
            
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        combined_array = []
        user_id = request_data.get('user_id')
        doc_ids = request_data.getlist('doc_id')
        doc_names = request_data.getlist('doc_name')
        
        docsUpload = request.FILES.getlist('docsUpload')
        folder_path = os.path.join(settings.MEDIA_ROOT,'media','Documents','SubCollege')

        file_url_list = []
        if docsUpload != []:
            for i in docsUpload:
                file_url=save_file(folder_path,i,request)
                file_url_list.append(file_url)
                
            for i in range(len(doc_ids)):
                file_url = file_url_list[i] if i < len(file_url_list) else None
                combined_array.append({
                    'document_id': doc_ids[i],
                    'document_name': doc_names[i],
                    'user_id': user_id,
                    'uploaded_file': file_url
                })
                data = {}
                user_doc = UserDocuments.objects.filter(isActive=True,user_id = user_id,document_url =file_url).update(isActive=True)
                
                # if user_doc is None:
                UserDocuments.objects.create(
                    document_id = doc_ids[i],
                    document_name = doc_names[i],
                    user_id = user_id,
                    document_url =file_url
                )
       
        
        response_={
                    "n": 1,
                    "msg": 'Files uploaded successfully',
                    "data":[]               
                }
        if encryped_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)
class UploadUserDocumentFormData(GenericAPIView):
    
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self,request): 
        
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
            
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        user_ids = request.data.getlist('user_id')
        doc_ids = request.data.getlist('doc_id')
        doc_names = request.data.getlist('doc_name')
        file_uploads = request.FILES.getlist('document_file_upload')

        # Creating the list of dictionaries
        result = [
            {
                'user_id': user_id,
                'doc_id': doc_id,
                'doc_name': doc_name,
                'document_file_upload': file_upload,
            }
            for user_id, doc_id, doc_name, file_upload in zip(user_ids, doc_ids, doc_names, file_uploads)
        ]
            
    
        docsUpload = request.FILES.getlist('document_file_upload')
        folder_path = os.path.join(settings.MEDIA_ROOT,'media','Documents','Faculty')

        file_url_list = []
        for i in result:
     
            file_url=save_file(folder_path,i['document_file_upload'],request)
            user_doc = UserDocuments.objects.filter(isActive=True,user_id = i['user_id'],document_url =file_url).update(isActive=True)
            
            # if user_doc is None:
            UserDocuments.objects.create(
                document_id = i['doc_id'],
                document_name = i['doc_name'],
                user_id = i['user_id'],
                document_url =file_url
            )

        
        
        response_={
                    "n": 1,
                    "msg": 'Files uploaded successfully',
                    "data":[]               
                }
        if encryped_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)
class DeleteDocument(GenericAPIView):
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)
    def post(self,request): 
        
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
            
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        updated_of_user_id =request_data.get('document_id')
        if updated_of_user_id is None or updated_of_user_id == "":
            response_={
                        "n": 0,                    
                        "msg": 'Document id is required',
                        "data":[],                  
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
            
        user_object = UserDocuments.objects.filter(id=updated_of_user_id,isActive=True).first()
        if user_object is None:
            response_={
                        "n": 0,                    
                        "msg": 'Document center not Found',
                        "data":[],                  
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
            
        data = {}

 

        data['updatedBy'] = str(request.user.id)
        data['updatedAt'] = timezone.now()
        data['isActive'] = False
        
        
        serializer = UserDocumentSerializer(user_object,data=data,partial=True)
        if serializer.is_valid():
            serializer.save()
            response_={
                        "n": 1,
                        "msg": 'Document deleted successfully',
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
                        "msg": 'Document center not deleted',
                        "data":[]                     
                    }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
class UserDetails(GenericAPIView):
    
    authentication_classes=[UserAdminJWTAuthentication]
    permission_classes = (permissions.IsAuthenticated,)

    def post(self,request): 
        
        encryped_header = ""
        if 'encrypted' in request.headers.keys():
            encryped_header = request.headers.get('encrypted')
            
        request_data, error_response = handle_request_body(request)
        if error_response:
            return error_response
        
        user_id = request_data.get('id')
        if user_id is None or user_id == "":
            response_={
                    "n": 0,
                    "msg": 'User not found',
                    "data":[]                        
                }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
        user_object = UserAdmin.objects.filter(id=user_id).first()
        if user_object is None:
            response_={
                    "n": 0,
                    "msg": 'User not found',
                    "data":[]                        
                }
            if encryped_header == "1" :
                data_to_serialize = convert_decimals_to_float(response_)
                encdata = encrypt_data(json.dumps(data_to_serialize))
                return Response(encdata,status=200)
            else:
                return Response(response_,status=200)
            
        serializer = UserAdminSerializer(user_object)
        serializer_data = serializer.data
        user_doc_object = UserDocuments.objects.filter(isActive=True,user_id=user_id)
   
        user_doc_ser = UserDocumentSerializer(user_doc_object,many=True)

        documents_required_object = Documents.objects.filter(isActive=True,role=serializer.data['user_type'])
        documents_required_ser = DocumentsSerializer(documents_required_object,many=True)
        
        for d in documents_required_ser.data:
            doc_object = UserDocuments.objects.filter(isActive=True,user_id=user_id,document_id=d['id']).first()
            if doc_object is not None:
                d['uploaded_proof'] = doc_object.document_url
            else:
                d['uploaded_proof'] = ""
            
        country_name = ""
        state_name = ""
        if serializer.data['country'] is not None and serializer.data['country'] != "":
            country_object = Country.objects.filter(id=serializer.data['country']).first()
            if country_object is not None:
                country_name = country_object.name
            else:
                country_name = ""
        else:
            country_name = ""
        if serializer.data['state'] is not None and serializer.data['state'] != "":
            state_object = State.objects.filter(id=serializer.data['state']).first()
            if state_object is not None:
                state_name = state_object.name
            else:
                state_name = ""
        else:
            state_name = ""

        course_ids = list(CollegeCourses.objects.filter(isActive=True,college_id=user_id).values_list('course_id',flat=True))

        
        serializer_data.update({
            "document_data":user_doc_ser.data,
            "proof_data":documents_required_ser.data,
            "state_name":state_name,
            "country_name":country_name,
            "course_ids":course_ids,
        })
        response_={
                    "n": 1,
                    "msg": 'User data fetched successfully',
                    "data":serializer_data                       
                }
        if encryped_header == "1" :
            data_to_serialize = convert_decimals_to_float(response_)
            encdata = encrypt_data(json.dumps(data_to_serialize))
            return Response(encdata,status=200)
        else:
            return Response(response_,status=200)







# ==============================================================================================================
# Unknown
# ==============================================================================================================
        
class CheckAndDecyptData(GenericAPIView):

    def post(self,request):

        data = request.data.get('data')
        
        if data is not None and data != "":
            decrypt_to_data = json.loads(decrypt_data(data))
            return Response(decrypt_to_data,status=200)
        else:
            response_={
                    'status':'failed',
                    'msg':'Please provid data to decrypt',
                    'data':[]
                                
                }
            return Response(response_,status=200)
        
class GetPublicKey(GenericAPIView):
    
    def get(self,request):
        with open('public_key.pem', 'rb') as pub_file:
            public_key = pub_file.read().decode()
        response_={
                'n':1,
                'msg':'Public key fetched',
                'data':public_key                            
            }
        return Response(response_,status=200)


