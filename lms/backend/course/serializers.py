from rest_framework import serializers
from .models import *
from master.models import *

class CourseSerializer(serializers.ModelSerializer):
    class Meta:
        model = Course
        fields ="__all__"
class CustomCourseSerializer(serializers.ModelSerializer):

    category_name = serializers.SerializerMethodField()
    def get_category_name(self, obj):
        if str(obj.category_id) is not None and str(obj.category_id) !='':
            cor_obj=Category.objects.filter(id=obj.category_id,isActive=True).first()
            if cor_obj is not None:
                return cor_obj.category_name
            else:
                return ''
        else:
            return ''

    subCategory_name = serializers.SerializerMethodField()
    def get_subCategory_name(self, obj):
        if str(obj.sub_category_id) is not None and str(obj.sub_category_id) !='':
            cor_obj=Sub_Category.objects.filter(id=obj.sub_category_id,isActive=True).first()
            if cor_obj is not None:
                return cor_obj.sub_name
            else:
                return ''
        else:
            return ''
        
    class Meta:
        model = Course
        fields ="__all__"
class CourseSubjectSerializer(serializers.ModelSerializer):

    subject_name = serializers.SerializerMethodField()
    def get_subject_name(self, obj):
        if str(obj.subject_id) is not None and str(obj.subject_id) !='':
            cor_obj=Subject.objects.filter(id=obj.subject_id,isActive=True).first()
            if cor_obj is not None:
                return cor_obj.subject_name
            else:
                return ''
        else:
            return ''
    class Meta:
        model = CourseSubjects
        fields ="__all__"

class StudyMaterialSerializer(serializers.ModelSerializer):
    class Meta:
        model = StudyMaterial
        fields ="__all__"

class LessonPlanUnitSerializer(serializers.ModelSerializer):
    class Meta:
        model = LessonPlanUnit
        fields ="__all__"

class SubjectSerializer(serializers.ModelSerializer):
    class Meta:
        model = Subject
        fields ="__all__"

class CourseSubjectsSerializer(serializers.ModelSerializer):
    class Meta:
        model = CourseSubjects
        fields ="__all__"


