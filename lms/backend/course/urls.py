from .electronic_resources import ElectronicResourceCatalog
from django.contrib import admin
from django.urls import path,include
from .import views as v
from .workspace import DownloadStudyMaterial, MaterialPublication, StudyMaterialLibrary


urlpatterns = [
        path("electronic-resources", ElectronicResourceCatalog.as_view()),
        path("electronic-resources/<int:resource_id>", ElectronicResourceCatalog.as_view()),

        path('add-course',v.AddCourse.as_view(),name='post'),
        path('college-course-filter-list',v.CollegeCourseFilterList.as_view(),name='post'),
        path('college-course-list',v.CollegeCourseList.as_view(),name='post'),
        path('deactivate-course',v.DeactivateCourse.as_view(),name='post'),
        path('activate-course',v.ActivateCourse.as_view(),name='post'),
        path('delete-course',v.DeleteCourse.as_view(),name='post'),
        path('update-course',v.UpdateCourse.as_view(),name='post'),
        path('get-course-details',v.getCoursedetails.as_view(),name='post'),

        path('add-subject',v.AddSubject.as_view(),name='post'),
        path('college-subject-filter-list',v.CollegeSubjectFilterList.as_view(),name='post'),
        path('college-subject-list',v.CollegeSubjectList.as_view(),name='post'),
        path('delete-subject',v.DeleteSubject.as_view(),name='post'),
        path('update-subject',v.UpdateSubject.as_view(),name='post'),
        path('get-subject-details',v.GetSubjectdetails.as_view(),name='post'),
        path('deactivate-subject',v.DeactivateSubject.as_view(),name='post'),
        path('activate-subject',v.ActivateSubject.as_view(),name='post'),

        path('get-course-classes',v.GetCourseClases.as_view(),name='post'),
        path('get-class-semesters',v.GetClassSemesters.as_view(),name='post'),
        path('get-course-semesters',v.GetCourseSemesters.as_view(),name='post'),
        path('subject-list-by-course-and-semester',v.SubjectListByCourseAndSemester.as_view(),name='post'),
        path('get-faculty-subjects-by-academic-year-course-class-semester',v.GetFacultySubjectsByAcademicYearCourseClassSemester.as_view(),name='post'),
        path('allocate-subjects-to-student',v.AllocateSubjectToStudent.as_view(),name='post'),
        path('remove-subject-from-student', v.RemoveSubjectFromStudent.as_view(), name='remove-subject-from-student'),


        path('bulk-upload-lesson-plan',v.BulkUploadLessonPlan.as_view(),name='post'),
        path('upload-study-material',v.UploadStudyMaterial.as_view(),name='post'),
        path('lecture-study-material-context', v.LectureStudyMaterialContext.as_view(), name='lecture-study-material-context'),
        path('study-material-library', StudyMaterialLibrary.as_view(), name='study-material-library'),
        path('study-material-library/<int:item_id>/download', DownloadStudyMaterial.as_view(), name='download-study-material'),
        path('study-material-library/<int:material_id>/publication', MaterialPublication.as_view(), name='study-material-publication'),

        path('bulk-upload-lesson-plan-lectures',v.BulkUploadLessonPlanLectures.as_view(),name='bulk-upload-lesson-plan-lectures'),
        path('lesson-plan-filter-list',v.LessonPlanFilterList.as_view(),name='post'),
        path('get-lesson-plan-details',v.GetLessonPlanDetails.as_view(),name='post'),
        path('delete-lesson-plan',v.DeleteLessonPlan.as_view(),name='post'),

        path('get-department-staff-list',v.GetDepartmentStaffList.as_view(),name='post'),
        path('allocate-subjects-to-faculty',v.AllocateSubjectsToFaculty.as_view(),name='post'),
        path('get-allocated-subjects-of-faculty',v.GetAllocatedSubjectsOfFaculty.as_view(),name='post'),
        path('faculty-subject-allocation-status', v.FacultySubjectAllocationStatus.as_view()),
        path('get-lesson-plan-units-for-the-day',v.GetLessonPlanUnitsForTheDay.as_view(),name='post'),


]
