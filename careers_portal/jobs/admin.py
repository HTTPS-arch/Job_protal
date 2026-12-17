import csv
from django.conf import settings
from pathlib import Path

from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count
from django.http import FileResponse, Http404, HttpResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.text import slugify

from .models import Application, Company, Department, EmailOTP, Job

admin.site.site_header = 'Avalanche High-Tech Enterprises HR Panel'
admin.site.site_title = 'Avalanche HR'
admin.site.index_title = 'Careers Management'


class ApplicationInline(admin.TabularInline):
    model = Application
    extra = 0
    can_delete = False
    show_change_link = True
    fields = ('full_name', 'email', 'phone', 'status', 'applied_at')
    readonly_fields = fields

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    search_fields = ('name',)



@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    list_display = (
        'title',
        'job_code',
        'department',
        'location',
        'job_type',
        'closing_date',
        'is_active',
        'is_expired',
        'application_count',
    )

    list_filter = (
        'job_type',
        'location',
        'is_active',
        'is_expired',
        'is_remote',
    )

    search_fields = (
        'title',
        'job_code',
        'description',
        'location',
        'city',
        'state',
    )

    prepopulated_fields = {'slug': ('title',)}
    inlines = [ApplicationInline]

    actions = ['close_jobs', 'reopen_jobs']

    fieldsets = (
        ('Basic Information', {
            'fields': (
                'title',
                'slug',
                'department',
                'location',
                'job_type',
                'experience',
                'description',
                'responsibilities',
                'requirements',
            )
        }),
        ('Google for Jobs - Location', {
            'fields': (
                'is_remote',
                'street_address',
                'city',
                'state',
                'postal_code',
                'country',
            )
        }),
        ('Google for Jobs - Salary', {
            'fields': (
                'salary_min',
                'salary_max',
                'salary_currency',
                'salary_period',
                'salary_range',
            )
        }),
        ('Google for Jobs - Publishing', {
            'fields': (
                'job_code',
                'date_posted',
                'closing_date',
                'direct_apply',
            )
        }),
        ('Job Status', {
            'fields': (
                'is_active',
                'is_expired',
            )
        }),
        ('System Information', {
            'fields': (
                'created_at',
                'updated_at',
            )
        }),
    )

    readonly_fields = (
        'job_code',
        'date_posted',
        'direct_apply',
        'is_expired',
        'created_at',
        'updated_at',
    )

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            app_count=Count('applications')
        )

    @admin.display(description='Applications', ordering='app_count')
    def application_count(self, obj):
        return obj.app_count

    @admin.action(description='Close selected jobs')
    def close_jobs(self, request, queryset):
        count = queryset.update(
            is_active=False,
            is_expired=True,
        )

        self.message_user(
            request,
            f'{count} job(s) closed and marked expired.',
            messages.SUCCESS,
        )

    @admin.action(description='Reopen selected jobs')
    def reopen_jobs(self, request, queryset):
        today = timezone.localdate()

        eligible_jobs = queryset.filter(closing_date__gte=today)

        count = eligible_jobs.update(
            is_active=True,
            is_expired=False,
        )

        skipped = queryset.count() - count

        self.message_user(
            request,
            f'{count} job(s) reopened. {skipped} overdue job(s) skipped.',
            messages.WARNING if skipped else messages.SUCCESS,
        )



def _safe(value):
    """Excel formula injection se bachne ke liye."""
    value = str(value)
    return "'" + value if value[:1] in ('=', '+', '-', '@') else value


@admin.register(Application)
class ApplicationAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'job', 'email', 'phone', 'status',
                    'applied_at', 'resume_link')
    list_filter = ('job', 'status')
    search_fields = ('full_name', 'email', 'job__title')
    actions = ['export_csv']

    # Sirf status aur internal_notes editable
    fields = ('job', 'full_name', 'email', 'phone', 'linkedin_url',
              'portfolio_url', 'cover_letter', 'resume_link', 'applied_at',
              'status', 'internal_notes')
    readonly_fields = ('job', 'full_name', 'email', 'phone', 'linkedin_url',
                       'portfolio_url', 'cover_letter', 'resume_link', 'applied_at')

    def has_add_permission(self, request):
        return False  # applications sirf public site se aati hain

    # --- Resume download (sirf logged-in staff ke liye) ---
    def get_urls(self):
        custom = [
            path('<int:pk>/resume/',
                 self.admin_site.admin_view(self.download_resume),
                 name='jobs_application_resume'),
        ]
        return custom + super().get_urls()  # custom pehle, warna admin ka catch-all pakad leta hai

    def download_resume(self, request, pk):
        obj = self.get_object(request, str(pk))
        if obj is None or not obj.resume:
            raise Http404('Resume not found')
        if not self.has_view_permission(request, obj):
            raise PermissionDenied
        try:
            fh = obj.resume.open('rb')
        except FileNotFoundError:
            raise Http404('Resume file missing')
        ext = Path(obj.resume.name).suffix
        filename = f'{slugify(obj.full_name) or "applicant"}-resume{ext}'
        return FileResponse(fh, as_attachment=True, filename=filename)

    @admin.display(description='Resume')
    def resume_link(self, obj):
        if obj.pk and obj.resume:
            url = reverse('admin:jobs_application_resume', args=[obj.pk])
            return format_html('<a href="{}">Download resume</a>', url)
        return '-'

    @admin.action(description='Export selected to CSV')
    def export_csv(self, request, queryset):
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="applications.csv"'
        writer = csv.writer(response)
        writer.writerow(['Job', 'Name', 'Email', 'Phone', 'Status', 'Applied at'])
        for a in queryset.select_related('job'):
            writer.writerow([
                _safe(a.job.title), _safe(a.full_name), _safe(a.email), _safe(a.phone),
                a.get_status_display(),
                timezone.localtime(a.applied_at).strftime('%Y-%m-%d %H:%M'),
            ])
        return response

@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ('name', 'email', 'domain', 'contact_person_name', 'email_verified', 'approval_status', 'created_at')
    list_filter = ('approval_status', 'email_verified', 'phone_verified', 'created_at')
    search_fields = ('name', 'email', 'domain', 'contact_person_email', 'gstin', 'cin', 'pan')
    readonly_fields = ('user', 'created_at', 'updated_at', 'reviewed_at', 'gst_certificate_link', 'incorporation_certificate_link')
    actions = ['mark_verified', 'mark_rejected', 'suspend_companies', 'request_more_information']
    fieldsets = (
        ('Company identity', {'fields': ('name', 'email', 'website', 'domain', 'address', 'phone', 'phone_verified')}),
        ('Contact person', {'fields': ('contact_person_name', 'contact_person_email', 'email_verified')}),
        ('Business identifiers', {'fields': ('gstin', 'cin', 'pan')}),
        ('Verification documents', {'fields': ('gst_certificate_link', 'incorporation_certificate_link')}),
        ('Review', {'fields': ('approval_status', 'review_notes', 'requested_information', 'reviewed_at')}),
        ('System', {'fields': ('user', 'created_at', 'updated_at')}),
    )

    def save_model(self, request, obj, form, change):
        previous_status = None
        previous_request = ''
        if change:
            old = Company.objects.filter(pk=obj.pk).first()
            if old:
                previous_status = old.approval_status
                previous_request = old.requested_information
        if previous_status != obj.approval_status:
            obj.reviewed_at = timezone.now()
        super().save_model(request, obj, form, change)
        if change and (previous_status != obj.approval_status or previous_request != obj.requested_information):
            self.notify_company(obj, previous_status)

    def notify_company(self, obj, old_status=None):
        recipient = obj.contact_person_email or obj.email
        if not recipient:
            return
        if old_status == obj.approval_status and obj.requested_information:
            subject = 'Additional information required for company verification'
            message = f'Hello {obj.contact_person_name or obj.name},\n\nPlease provide the following information to continue verification:\n{obj.requested_information}'
        else:
            subject = f'Company registration status: {obj.get_approval_status_display()}'
            message = f'Hello {obj.contact_person_name or obj.name},\n\nYour company registration status is now: {obj.get_approval_status_display()}.\n'
            if obj.review_notes:
                message += f'Admin note: {obj.review_notes}\n'
        try:
            from django.core.mail import send_mail
            send_mail(subject, message, getattr(settings, 'DEFAULT_FROM_EMAIL', None), [recipient], fail_silently=False)
        except Exception:
            import logging
            logging.getLogger(__name__).exception('Company review notification failed')

    @admin.display(description='GST certificate')
    def gst_certificate_link(self, obj):
        if obj.gst_certificate:
            return format_html('<a href="{}">Download GST certificate</a>', reverse('admin:jobs_company_document', args=[obj.pk, 'gst']))
        return 'Not uploaded'

    @admin.display(description='Incorporation certificate')
    def incorporation_certificate_link(self, obj):
        if obj.incorporation_certificate:
            return format_html('<a href="{}">Download incorporation certificate</a>', reverse('admin:jobs_company_document', args=[obj.pk, 'incorporation']))
        return 'Not uploaded'

    def get_urls(self):
        custom = [path('<int:pk>/document/<str:kind>/', self.admin_site.admin_view(self.download_document), name='jobs_company_document')]
        return custom + super().get_urls()

    def download_document(self, request, pk, kind):
        from django.http import FileResponse, Http404
        obj = self.get_object(request, str(pk))
        field = {'gst': 'gst_certificate', 'incorporation': 'incorporation_certificate'}.get(kind)
        if not obj or not field or not getattr(obj, field):
            raise Http404('Document not found')
        if not self.has_view_or_change_permission(request, obj):
            raise PermissionDenied
        file_field = getattr(obj, field)
        return FileResponse(file_field.open('rb'), as_attachment=True, filename=Path(file_field.name).name)

    @admin.action(description='Mark selected companies Verified')
    def mark_verified(self, request, queryset):
        for company in queryset:
            old = company.approval_status
            company.approval_status = Company.ApprovalStatus.VERIFIED
            company.reviewed_at = timezone.now()
            company.save(update_fields=['approval_status', 'reviewed_at', 'updated_at'])
            self.notify_company(company, old)
        self.message_user(request, 'Selected companies marked Verified.', messages.SUCCESS)

    @admin.action(description='Reject selected companies')
    def mark_rejected(self, request, queryset):
        for company in queryset:
            old = company.approval_status
            company.approval_status = Company.ApprovalStatus.REJECTED
            company.reviewed_at = timezone.now()
            company.save(update_fields=['approval_status', 'reviewed_at', 'updated_at'])
            self.notify_company(company, old)
        self.message_user(request, 'Selected companies rejected.', messages.WARNING)

    @admin.action(description='Suspend selected companies')
    def suspend_companies(self, request, queryset):
        for company in queryset:
            old = company.approval_status
            company.approval_status = Company.ApprovalStatus.SUSPENDED
            company.reviewed_at = timezone.now()
            company.save(update_fields=['approval_status', 'reviewed_at', 'updated_at'])
            self.notify_company(company, old)
        self.message_user(request, 'Selected companies suspended.', messages.WARNING)

    @admin.action(description='Request more information (enter details in each company record first)')
    def request_more_information(self, request, queryset):
        for company in queryset:
            if company.requested_information:
                self.notify_company(company, company.approval_status)
        self.message_user(request, 'Information request notifications sent where request text was entered.', messages.SUCCESS)


@admin.register(EmailOTP)
class EmailOTPAdmin(admin.ModelAdmin):
    list_display = ('email', 'created_at', 'expires_at', 'attempts', 'consumed_at', 'locked_at')
    search_fields = ('email',)
    readonly_fields = ('email', 'code_hash', 'ip_address', 'created_at', 'expires_at', 'attempts', 'consumed_at', 'locked_at')
    def has_add_permission(self, request):
        return False


from .models import CandidateProfile, CandidateEmailOTP

@admin.register(CandidateProfile)
class CandidateProfileAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'user', 'phone', 'email_verified', 'created_at')
    search_fields = ('full_name', 'user__email', 'phone')
    readonly_fields = ('created_at', 'updated_at')

@admin.register(CandidateEmailOTP)
class CandidateEmailOTPAdmin(admin.ModelAdmin):
    list_display = ('email', 'created_at', 'expires_at', 'attempts', 'consumed_at')
    search_fields = ('email',)
    readonly_fields = ('email', 'code_hash', 'registration_data', 'created_at', 'expires_at', 'attempts', 'consumed_at')
