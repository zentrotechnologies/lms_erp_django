from . import views
from . import portal
from .dashboard import DashboardStatistics
from .navigation import MyMenu
from .notifications import MyNotifications
from .college_masters import OrganizationCollegeMasters, OrganizationMasterCatalog, SharedMasterCatalog
from .organization_workspace import OrganizationCollegeOptions, OrganizationCollegeAssignments, OrganizationWorkspace
from django.urls import include, path

urlpatterns = [
    path("organization/college-options", OrganizationCollegeOptions.as_view()),
    path("organization/master-catalog", OrganizationMasterCatalog.as_view()),
    path("shared-master-catalog", SharedMasterCatalog.as_view()),
    path("organization/colleges/<int:college_id>/masters", OrganizationCollegeMasters.as_view()),
    path("organization/colleges", OrganizationWorkspace.as_view()),
    path("organization/colleges/<int:college_id>", OrganizationWorkspace.as_view()),
    path("organization/colleges/<int:college_id>/assignments", OrganizationCollegeAssignments.as_view()),
    #Authentication
    path('login',views.UserLogin.as_view(), name='post'),
    path('logout',views.UserLogout.as_view(), name='post'),
    path('my-profile', portal.SelfProfile.as_view(), name='my-profile'),
    path('dashboard-statistics', DashboardStatistics.as_view(), name='dashboard-statistics'),
    path('notifications', MyNotifications.as_view(), name='my-notifications'),
    path('my-menu', MyMenu.as_view(), name='my-menu'),
    path('portal-faculty', portal.PortalFaculty.as_view(), name='portal-faculty'),
    path('change-password', portal.PortalChangePassword.as_view(), name='portal-change-password'),
    path('request-password-reset', portal.PortalResetRequest.as_view(), name='portal-reset-request'),
    path('confirm-password-reset', portal.PortalResetConfirm.as_view(), name='portal-reset-confirm'),

    # Super Admin
    path('add-admin',views.AddAdmin.as_view(), name='post'),

    # Org Admin
    path('add-oraganisation',views.AddOrganisation.as_view(), name='post'),

    # College Admin
    path('add-college',views.AddCollege.as_view(), name='post'),
    path('update-college',views.UpdateCollege.as_view(), name='post'),
    path('delete-college',views.DeleteCollege.as_view(), name='post'),
    path('college-list',views.CollegeList.as_view(), name='post'),
    path('college-details',views.CollegeDetails.as_view(), name='post'),

    

    #country
    path('search-cities',views.SearchCities.as_view(), name='post'),
    path('search-states',views.SearchStates.as_view(), name='post'),
    path('search-country',views.SearchCountry.as_view(), name='post'),

    #faculty
    path('add-faculty',views.AddFaculty.as_view(), name='post'),
    path('faculty-list',views.FacultyList.as_view(), name='get'),
    path('update-faculty',views.UpdateFaculty.as_view(), name='post'),
    path('delete-faculty',views.DeleteFaculty.as_view(), name='post'),



    path('main-role-list',views.MainRoleList.as_view(), name='post'),
    path('menu-details',views.MenuDetailList.as_view(),name='post'),
    path('add-permission',views.AddPermission.as_view(), name='post'),
    path('get-permission',views.GetPermission.as_view(), name='post'),
    path('get-usertype-permission',views.GetUserTypePermission.as_view(), name='post'),
    
    #user docs
    path('delete-user-documents',views.DeleteUserDocuments.as_view(), name='post'),
    path('user-upload-docs',views.UploadUserDocument.as_view(), name='post'),
    path('user-upload-documents',views.UploadUserDocumentFormData.as_view(), name='post'),
    path('user-details',views.UserDetails.as_view(), name='post'),
    path('delete-document',views.DeleteDocument.as_view(), name='post'),
    
    path('check-decrypt-data',views.CheckAndDecyptData.as_view(), name='post'),
    path('get-public-key',views.GetPublicKey.as_view(), name='post'),
]
