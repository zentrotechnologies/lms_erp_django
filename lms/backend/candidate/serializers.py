from rest_framework import serializers
from .models import *
from adminauth.models import *
class CandidateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Candidate
        fields ="__all__"
        
        
class CandidateDocumentsSerializer(serializers.ModelSerializer):
    class Meta:
        model = CandidateDocuments 
        fields ="__all__"


class AdmissionApplicationSerializer(serializers.ModelSerializer):
    class Meta:
        model = AdmissionApplication
        fields = "__all__"


class CandidateEducationSerializer(serializers.ModelSerializer):
    class Meta:
        model = CandidateEducation
        fields = "__all__"


class CandidatePhotoSignatureSerializer(serializers.ModelSerializer):
    class Meta:
        model = CandidatePhotoSignature
        fields = "__all__"
        


class CustomCandidateSerializer(serializers.ModelSerializer):

    city_name = serializers.SerializerMethodField()
    def get_city_name(self, obj):
        if str(obj.city) is not None and str(obj.city) !='':
            cor_obj=Cities.objects.filter(id=obj.city).first()
            if cor_obj is not None:
                return cor_obj.name
            else:
                return ''
        else:
            return ''
    class Meta:
        model = Candidate
        fields ="__all__"