from .staff_reports import StaffLectureReport
from .batch_workspace import PracticalBatches
from django.contrib import admin
from django.urls import path,include
from .import views as v
from .workspace import MyTimetable
from .visiting_lectures import GuestRegister, VisitingLectures, VisitingLectureSlots


urlpatterns = [

    path('add-schedule',v.AddSchedule.as_view(),name='add-schedule'),
    path('update-schedule',v.UpdateSchedule.as_view(),name='update-schedule'),
    path('delete-schedule',v.DeleteSchedule.as_view(),name='delete-schedule'),
    path('get-schedule-by-id',v.GetScheduleById.as_view(),name='get-schedule-by-id'),
    path('filter-schedule-api',v.ScheduleFilterApi.as_view(),name='filter-schedule-api'),
    path('schedule-calender-events',v.ScheduleCalenderEvents.as_view(),name='schedule-calender-events'),

    path('timetable-template-list',v.TimetableTemplateListByYearSemester.as_view(),name='timetable-template-list'),
    path('timetable-by-filters',v.TimetableTimeTableByFilters.as_view(),name='timetable-by-filters'),
    path('semester-list-by-course',v.SemesterListByCourse.as_view(),name='semester-list-by-course'),
    path('slot-edit',v.TemplateSlotEdit.as_view(),name='template-edit'),
    path('slot-details',v.TemplateSlotDetails.as_view(),name='template-details'),


    path('template-delete',v.TemplateDelete.as_view(),name='template-delete'),
    path('template-details',v.TemplateDetails.as_view(),name='template-details'),
    path('add-template',v.AddTemplate.as_view(),name='add-template'),
    path('staff-lecture-report', StaffLectureReport.as_view()),
    path('practical-batches', PracticalBatches.as_view()),
    path('template-validity', v.TemplateValidity.as_view(), name='template-validity'),


    


    path('filter-faculty-schedule-pending-requests-list-api',v.FilterFacultySchedulePendingRequestsListApi.as_view(),name='filter-faculty-schedule-pending-requests-list-api'),
    path('filter-faculty-schedule-approved-requests-list-api',v.FilterFacultyScheduleApprovedRequestsListApi.as_view(),name='filter-faculty-schedule-approved-requests-list-api'),
    path('filter-faculty-schedule-decline-requests-list-api',v.FilterFacultyScheduleDeclineRequestsListApi.as_view(),name='filter-faculty-schedule-decline-requests-list-api'),

    path('approve-schedule-request',v.ApproveScheduleRequest.as_view(),name='approve-schedule-request'),
    path('decline-schedule-request',v.DeclineScheduleRequest.as_view(),name='decline-schedule-request'),
    path('reschedule-request',v.RescheduleRequest.as_view(),name='reschedule-request'),
    
    path('filter-faculty-current-schedule-list-api',v.FacultyCurrentScheduleFilterApi.as_view(),name='filter-faculty-current-schedule-list-api'),
    path('filter-faculty-upcoming-schedule-list-api',v.FacultyUpcomingScheduleFilterApi.as_view(),name='filter-faculty-upcoming-schedule-list-api'),
    path('filter-faculty-previous-schedule-list-api',v.FacultyPreviousScheduleFilterApi.as_view(),name='filter-faculty-previous-schedule-list-api'),
    
    path('get-schedule-attendance',v.GetScheduleAttendance.as_view(),name='get-schedule-attendance'),
    path('get-schedule-candidates-attendance',v.GetScheduleCandidatesAttendance.as_view(),name='get-schedule-candidates-attendance'),
    path('class-list-by-course',v.ClassListByCourse.as_view(),name='post'),

    path('lecture-type-dropdown',v.LectureTypeDropdown.as_view(),name='lecture-type-dropdown'),
    path('subject-dropdown',v.SubjectDropdown.as_view(),name='subject-dropdown'),
    path('faculty-dropdown',v.FacultyDropdown.as_view(),name='faculty-dropdown'),
    path('location-dropdown',v.LocationDropdown.as_view(),name='location-dropdown'),



    path('available-faculty-by-subjects',v.AvailableFacultyListByTimeSlotSubject.as_view(),name='available-faculty-by-subjects'),
    path('get-faculty-lectures-for-the-day',v.GetFacultyLecturesForTheDay.as_view(),name='get-faculty-lectures-for-the-day'),

    path('save-new-lecture-entry',v.SaveNewLectureEntry.as_view(),name='save-new-lecture-entry'),
    path('complete-saved-lecture-unit', v.CompleteSavedLectureUnit.as_view(), name='complete-saved-lecture-unit'),
    path('get-students-list-for-the-lecture',v.GetStidentsListForTheLecture.as_view(),name='get-students-list-for-the-lecture'),
    path("executed-lecture-entry-list",v.ExecutedLectureEntryList.as_view(),name="executed-lecture-entry-list",),
    path("visiting-lectures", VisitingLectures.as_view()),
    path("visiting-lectures/slots", VisitingLectureSlots.as_view()),
    path("visiting-lectures/<int:visit_id>/register", GuestRegister.as_view()),
    path("my-timetable", MyTimetable.as_view(), name="my-timetable"),
]
