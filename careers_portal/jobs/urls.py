
from django.urls import path
from . import views


urlpatterns = [
    # Public pages
    path('', views.home, name='home'),
    path('contact/', views.contact, name='contact'),
    path('jobs/', views.job_list, name='job_list'),
    path('jobs/<slug:slug>/', views.job_detail, name='job_detail'),
    path('jobs/<slug:slug>/apply/', views.apply_job, name='apply_job'),
    path('jobs/<slug:slug>/thank-you/', views.thank_you, name='thank_you'),

    # HR administration
    path('admin-login/', views.hr_admin_login, name='hr_admin_login'),
    path('hr-dashboard/', views.hr_dashboard, name='hr_dashboard'),
    path('admin-logout/', views.hr_admin_logout, name='hr_admin_logout'),

    # Company registration and OTP authentication
    path('company/register/', views.company_register, name='company_register'),
    path('company/login/', views.company_send_otp, name='company_send_otp'),
    path('company/verify-otp/', views.company_verify_otp, name='company_verify_otp'),
    path('company/phone/send-otp/', views.company_send_phone_otp, name='company_send_phone_otp'),
    path('company/phone/verify-otp/', views.company_verify_phone_otp, name='company_verify_phone_otp'),
    path('company/logout/', views.company_logout, name='company_logout'),

    # Company dashboard
    path('company/dashboard/', views.company_dashboard, name='company_dashboard'),

    # Company job management
    path('company/jobs/create/', views.company_post_job, name='company_post_job'),
    path('company/jobs/', views.company_my_jobs, name='company_my_jobs'),
    path('company/jobs/<int:pk>/edit/', views.company_edit_job, name='company_edit_job'),

    # Company application management
    path('company/applications/', views.company_applications, name='company_applications'),
    path(
        'company/applications/<int:pk>/status/',
        views.company_update_application_status,
        name='company_update_application_status',
    ),
    path(
        'company/applications/<int:pk>/resume/',
        views.company_download_resume,
        name='company_download_resume',
    ),
    path(
        'company/applications/<int:pk>/delete/',
        views.company_delete_application,
        name='company_delete_application',
    ),

    # Razorpay payments and job credits
    path('payment/', views.payment_plans, name='payment_plans'),
    path(
        'payment/create-order/',
        views.create_razorpay_order,
        name='create_razorpay_order',
    ),
    path(
        'payment/verify/',
        views.verify_razorpay_payment,
        name='verify_razorpay_payment',
    ),
    path(
        'payment/webhook/',
        views.razorpay_webhook,
        name='razorpay_webhook',
    ),
]
