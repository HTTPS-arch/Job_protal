
import json
import secrets
import urllib.parse
import urllib.request
import logging

from datetime import timedelta
from pathlib import Path
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login, logout
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.forms import AuthenticationForm
from django.contrib.admin.views.decorators import staff_member_required
from django.core.mail import send_mail
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import FileResponse, Http404, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.utils.text import slugify
from django.utils.html import strip_tags
from django.utils.safestring import mark_safe
from django.views.decorators.http import require_POST

from .forms import (
    ApplicationForm,
    CompanyRegistrationForm,
    EmailOTPForm,
    VerifyOTPForm,
    JobPostForm,
)

from .models import Application, Company, EmailOTP, Job


User = get_user_model()

OTP_TTL_MINUTES = 8
OTP_MAX_ATTEMPTS = 5
OTP_RATE_LIMIT = 3
OTP_RATE_WINDOW_MINUTES = 10

COMPANY_USER_SESSION_KEY = 'company_user_id'
COMPANY_EXPIRY_SESSION_KEY = 'company_auth_expires_at'

GENERIC_OTP_MESSAGE = (
    'If this email is eligible, a verification code will be sent shortly.'
)


# --------------------------------------------------
# COMPANY SESSION HELPERS
# --------------------------------------------------

def _company_session_active(request):
    user_id = request.session.get(COMPANY_USER_SESSION_KEY)
    expires_at = request.session.get(COMPANY_EXPIRY_SESSION_KEY)

    if not user_id or not expires_at:
        return False

    try:
        if int(timezone.now().timestamp()) >= int(expires_at):
            request.session.pop(COMPANY_USER_SESSION_KEY, None)
            request.session.pop(COMPANY_EXPIRY_SESSION_KEY, None)
            return False
    except (TypeError, ValueError):
        request.session.pop(COMPANY_USER_SESSION_KEY, None)
        request.session.pop(COMPANY_EXPIRY_SESSION_KEY, None)
        return False

    return True


def company_required(view_func):
    @wraps(view_func)
    def wrapper(request, *args, **kwargs):

        if not _company_session_active(request):
            return redirect('company_send_otp')

        company = Company.objects.select_related('user').filter(
            user_id=request.session.get(COMPANY_USER_SESSION_KEY),
            user__is_active=True,
        ).first()

        if not company:
            request.session.pop(COMPANY_USER_SESSION_KEY, None)
            request.session.pop(COMPANY_EXPIRY_SESSION_KEY, None)
            return redirect('company_send_otp')

        # Set company identity only for this request.
        # Django Admin authentication remains unchanged.
        request.user = company.user
        request.company = company

        return view_func(request, *args, **kwargs)

    return wrapper


# --------------------------------------------------
# GENERAL HELPERS
# --------------------------------------------------

def _client_ip(request):
    return request.META.get('REMOTE_ADDR') or None


def _captcha_valid(request):
    secret = getattr(settings, 'TURNSTILE_SECRET_KEY', '')
    site_key = getattr(settings, 'TURNSTILE_SITE_KEY', '')

    if not secret or not site_key:
        return not getattr(settings, 'TURNSTILE_REQUIRED', False)

    token = request.POST.get('cf-turnstile-response', '')

    if not token:
        return False

    data = urllib.parse.urlencode({
        'secret': secret,
        'response': token,
        'remoteip': _client_ip(request) or '',
    }).encode()

    try:
        req = urllib.request.Request(
            'https://challenges.cloudflare.com/turnstile/v0/siteverify',
            data=data,
        )

        with urllib.request.urlopen(req, timeout=5) as response:
            result = json.loads(response.read().decode())

        return bool(result.get('success'))

    except Exception:
        return False


# --------------------------------------------------
# COMPANY OTP SENDING
# --------------------------------------------------

def _send_company_otp(request, email):
    now = timezone.now()
    ip = _client_ip(request)

    since = now - timedelta(minutes=OTP_RATE_WINDOW_MINUTES)

    recent = EmailOTP.objects.filter(
        created_at__gte=since
    ).filter(
        Q(email=email) | Q(ip_address=ip)
    )

    if (
        recent.filter(email=email).count() >= OTP_RATE_LIMIT
        or (
            ip
            and recent.filter(ip_address=ip).count() >= OTP_RATE_LIMIT
        )
    ):
        return False

    company_user = User.objects.filter(
        email__iexact=email,
        is_active=True,
    ).first()

    if not company_user or not Company.objects.filter(
        user=company_user
    ).exists():
        return False

    code = f'{secrets.randbelow(1_000_000):06d}'

    with transaction.atomic():
        EmailOTP.objects.filter(
            email=email,
            consumed_at__isnull=True,
            locked_at__isnull=True,
        ).update(locked_at=now)

        challenge = EmailOTP.objects.create(
            email=email,
            code_hash=make_password(code),
            ip_address=ip,
            expires_at=now + timedelta(minutes=OTP_TTL_MINUTES),
        )

    try:
        send_mail(
            subject='Your company portal verification code',
            message=(
                f'Your verification code is {code}. '
                f'It expires in {OTP_TTL_MINUTES} minutes. '
                'If you did not request this code, ignore this email.'
            ),
            from_email=(
                getattr(settings, 'DEFAULT_FROM_EMAIL', None)
                or getattr(settings, 'EMAIL_HOST_USER', None)
            ),
            recipient_list=[email],
            fail_silently=False,
        )

    except Exception:
        challenge.locked_at = timezone.now()
        challenge.save(update_fields=['locked_at'])
        raise

    return True


# --------------------------------------------------
# PUBLIC PAGES
# --------------------------------------------------

def home(request):
    jobs = Job.objects.open().select_related('department')[:6]

    return render(
        request,
        'home.html',
        {'jobs': jobs},
    )


def contact(request):
    return render(request, 'contact.html')


def job_list(request):
    q = request.GET.get('q', '').strip()
    location = request.GET.get('location', '').strip()
    department = request.GET.get('department', '').strip()
    job_type = request.GET.get('job_type', '').strip()

    jobs = Job.objects.open().select_related('department')

    if q:
        jobs = jobs.filter(
            Q(title__icontains=q)
            | Q(description__icontains=q)
            | Q(location__icontains=q)
        )

    if location:
        jobs = jobs.filter(location__icontains=location)

    if department:
        jobs = jobs.filter(department__name__icontains=department)

    if job_type in Job.JobType.values:
        jobs = jobs.filter(job_type=job_type)

    page_obj = Paginator(jobs, 10).get_page(
        request.GET.get('page')
    )

    return render(
        request,
        'job_list.html',
        {
            'page_obj': page_obj,
            'search_query': q,
            'location': location,
            'department': department,
            'job_type': job_type,
            'job_types': Job.JobType.choices,
        },
    )


def job_detail(request, slug):
    job = get_object_or_404(
        Job.objects.open().select_related('company', 'department'),
        slug=slug,
    )

    job_json_ld = None

    valid_employer = (
        job.company is None
        or job.company.approval_status == Company.ApprovalStatus.APPROVED
    )

    if valid_employer:
        if job.company:
            employer_name = job.company.name
        else:
            employer_name = "Avalanche High-Tech Enterprises"

        description_parts = [
            strip_tags(job.description or ''),
            "Responsibilities:\n" + strip_tags(job.responsibilities or ''),
            "Requirements:\n" + strip_tags(job.requirements or ''),
        ]

        job_data = {
            "@context": "https://schema.org/",
            "@type": "JobPosting",
            "title": job.title,
            "description": "\n\n".join(
                part for part in description_parts if part.strip()
            ),
            "datePosted": (
                job.date_posted.isoformat()
                if job.date_posted
                else job.created_at.date().isoformat()
            ),
            "validThrough": (
                f"{job.closing_date.isoformat()}T23:59:59+05:30"
            ),
            "employmentType": {
                "full_time": "FULL_TIME",
                "part_time": "PART_TIME",
                "contract": "CONTRACTOR",
                "internship": "INTERN",
            }.get(job.job_type),
            "directApply": bool(job.direct_apply),
            "hiringOrganization": {
                "@type": "Organization",
                "name": employer_name,
            },
        }

        if job.is_remote:
            job_data["jobLocationType"] = "TELECOMMUTE"
            job_data["applicantLocationRequirements"] = {
                "@type": "Country",
                "name": job.country or "IN",
            }
        else:
            address = {
                "@type": "PostalAddress",
                "addressCountry": job.country or "IN",
            }

            if job.street_address:
                address["streetAddress"] = job.street_address

            if job.city or job.location:
                address["addressLocality"] = job.city or job.location

            if job.state:
                address["addressRegion"] = job.state

            if job.postal_code:
                address["postalCode"] = job.postal_code

            job_data["jobLocation"] = {
                "@type": "Place",
                "address": address,
            }

        if job.salary_min is not None or job.salary_max is not None:
            salary_value = {
                "@type": "QuantitativeValue",
                "unitText": job.salary_period,
            }

            if job.salary_min is not None:
                salary_value["minValue"] = float(job.salary_min)

            if job.salary_max is not None:
                salary_value["maxValue"] = float(job.salary_max)

            job_data["baseSalary"] = {
                "@type": "MonetaryAmount",
                "currency": job.salary_currency or "INR",
                "value": salary_value,
            }

        json_string = json.dumps(
            job_data,
            ensure_ascii=False,
        )

        json_string = (
            json_string
            .replace("<", "\\u003C")
            .replace(">", "\\u003E")
            .replace("&", "\\u0026")
        )

        job_json_ld = mark_safe(json_string)

    return render(
        request,
        'job_detail.html',
        {
            'job': job,
            'job_json_ld': job_json_ld,
        },
    )


def apply_job(request, slug):
    job = get_object_or_404(
        Job.objects.open(),
        slug=slug,
    )

    if request.method == 'POST':
        form = ApplicationForm(
            request.POST,
            request.FILES,
            job=job,
        )

        if form.is_valid():
            application = form.save(commit=False)
            application.job = job

            try:
                application.save()

            except IntegrityError:
                form.add_error(
                    'email',
                    'You have already applied for this position with this email.',
                )

            else:
                return redirect(
                    'thank_you',
                    slug=job.slug,
                )

    else:
        form = ApplicationForm(job=job)

    return render(
        request,
        'apply_job.html',
        {
            'job': job,
            'form': form,
        },
    )


def thank_you(request, slug):
    job = get_object_or_404(
        Job.objects.open(),
        slug=slug,
    )

    return render(
        request,
        'thank_you.html',
        {'job': job},
    )


# --------------------------------------------------
# COMPANY REGISTRATION
# --------------------------------------------------

def company_register(request):
    if _company_session_active(request):
        return redirect('company_dashboard')

    form = CompanyRegistrationForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        name = form.cleaned_data['company_name'].strip()
        email = form.cleaned_data['email']

        if User.objects.filter(email__iexact=email).exists() or Company.objects.filter(email__iexact=email).exists():
            messages.error(
                request,
                'This email address is already registered. Please use the company login page or another email address.',
            )
            return render(
                request,
                'company/register.html',
                {'form': form},
            )

        user = User.objects.create_user(
            username=email,
            email=email,
        )

        user.set_unusable_password()
        user.save(update_fields=['password'])

        Company.objects.create(
            user=user,
            name=name,
            email=email,
        )

        request.session['otp_email'] = email

        messages.success(
            request,
            'Company registration received. Verify your email to continue. '
            'Your account requires Super Admin approval before job posting.',
        )

        return redirect('company_send_otp')

    return render(
        request,
        'company/register.html',
        {'form': form},
    )


# --------------------------------------------------
# COMPANY OTP LOGIN
# --------------------------------------------------

def company_send_otp(request):
    if _company_session_active(request):
        return redirect('company_dashboard')

    email = request.session.get('otp_email', '')

    form = EmailOTPForm(
        initial={'email': email}
    )

    if request.method == 'POST':
        form = EmailOTPForm(request.POST)

        if form.is_valid():
            if not _captcha_valid(request):
                messages.error(
                    request,
                    'Verification could not be completed. Please try again.',
                )

            else:
                email = form.cleaned_data['email']

                try:
                    _send_company_otp(request, email)

                except Exception:
                    logging.exception(
                        "Company OTP email sending failed"
                    )
                    messages.error(
                        request,
                        'We could not send a code right now. Please try again later.'
                    )

                else:
                    request.session['otp_email'] = email
                    request.session['otp_requested_at'] = (
                        timezone.now().isoformat()
                    )

                    messages.info(request, GENERIC_OTP_MESSAGE)

                    return redirect('company_verify_otp')

    return render(
        request,
        'company/login.html',
        {
            'form': form,
            'turnstile_site_key': getattr(
                settings,
                'TURNSTILE_SITE_KEY',
                '',
            ),
        },
    )


def company_verify_otp(request):
    email = request.session.get('otp_email')

    if not email:
        return redirect('company_send_otp')

    form = VerifyOTPForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        now = timezone.now()
        user_to_login = None

        with transaction.atomic():
            challenge = EmailOTP.objects.select_for_update().filter(
                email=email,
                consumed_at__isnull=True,
                locked_at__isnull=True,
            ).order_by('-created_at').first()

            if (
                not challenge
                or challenge.expires_at <= now
                or challenge.attempts >= OTP_MAX_ATTEMPTS
            ):
                if challenge:
                    if (
                        challenge.expires_at <= now
                        or challenge.attempts >= OTP_MAX_ATTEMPTS
                    ):
                        challenge.locked_at = now
                        challenge.save(update_fields=['locked_at'])

                messages.error(
                    request,
                    'The code is invalid or expired. Request a new code.',
                )

            elif check_password(
                form.cleaned_data['otp'],
                challenge.code_hash,
            ):
                challenge.consumed_at = now
                challenge.save(update_fields=['consumed_at'])

                user = User.objects.filter(
                    email__iexact=email,
                    is_active=True,
                ).first()

                if user and Company.objects.filter(user=user).exists():
                    user_to_login = user
                else:
                    messages.error(
                        request,
                        'The code is invalid or expired. Request a new code.',
                    )

            else:
                challenge.attempts += 1

                if challenge.attempts >= OTP_MAX_ATTEMPTS:
                    challenge.locked_at = now

                challenge.save(
                    update_fields=['attempts', 'locked_at']
                )

                messages.error(
                    request,
                    'The code is invalid or expired. Request a new code.',
                )

        if user_to_login:
            request.session.cycle_key()
            request.session[COMPANY_USER_SESSION_KEY] = user_to_login.pk

            company_session_age = getattr(
                settings,
                'COMPANY_SESSION_AGE',
                60 * 60 * 8,
            )

            request.session[COMPANY_EXPIRY_SESSION_KEY] = (
                int(now.timestamp()) + int(company_session_age)
            )

            request.session.pop('otp_email', None)
            request.session.pop('otp_requested_at', None)

            return redirect('company_dashboard')

    return render(
        request,
        'company/verify_otp.html',
        {
            'form': form,
            'email': email,
            'expires_in': OTP_TTL_MINUTES * 60,
        },
    )


# --------------------------------------------------
# COMPANY DASHBOARD
# --------------------------------------------------

@company_required
def company_dashboard(request):
    company = get_object_or_404(
        Company,
        user=request.user,
    )

    if company.approval_status == Company.ApprovalStatus.PENDING:
        return render(
            request,
            'company/pending_approval.html',
            {'company': company},
        )

    if company.approval_status == Company.ApprovalStatus.REJECTED:
        return render(
            request,
            'company/rejected.html',
            {'company': company},
        )

    if company.approval_status != Company.ApprovalStatus.APPROVED:
        return HttpResponseForbidden(
            'Invalid company approval status.'
        )

    company_jobs = Job.objects.filter(
        company=company,
    )

    context = {
        'company': company,
        'total_jobs': company_jobs.count(),
        'active_jobs': company_jobs.filter(
            is_active=True,
            is_expired=False,
        ).count(),
        'total_applications': Application.objects.filter(
            job__company=company,
        ).count(),
        'recent_jobs': company_jobs.order_by(
            '-created_at'
        )[:5],
    }

    return render(
        request,
        'company/dashboard.html',
        context,
    )


# --------------------------------------------------
# COMPANY LOGOUT
# --------------------------------------------------

@require_POST
def company_logout(request):
    # Remove only Company identity.
    # Never call Django logout() here.
    request.session.pop(COMPANY_USER_SESSION_KEY, None)
    request.session.pop(COMPANY_EXPIRY_SESSION_KEY, None)
    request.session.pop('otp_email', None)
    request.session.pop('otp_requested_at', None)

    return redirect('company_send_otp')


# --------------------------------------------------
# COMPANY JOB MANAGEMENT
# --------------------------------------------------

@company_required
def company_post_job(request):
    company = get_object_or_404(
        Company,
        user=request.user,
    )

    if company.approval_status != Company.ApprovalStatus.APPROVED:
        return redirect('company_dashboard')

    form = JobPostForm(request.POST or None)

    if request.method == 'POST' and form.is_valid():
        job = form.save(commit=False)

        base_slug = slugify(job.title) or 'job'
        slug = base_slug
        counter = 1

        while Job.objects.filter(slug=slug).exists():
            slug = f'{base_slug}-{counter}'
            counter += 1

        job.slug = slug
        job.company = company
        job.save()

        messages.success(
            request,
            'Your job has been posted successfully!',
        )

        return redirect('company_my_jobs')

    return render(
        request,
        'company/post_job.html',
        {
            'form': form,
            'company': company,
        },
    )


@company_required
def company_edit_job(request, pk):
    company = get_object_or_404(
        Company,
        user=request.user,
    )

    if company.approval_status != Company.ApprovalStatus.APPROVED:
        return redirect('company_dashboard')

    job = get_object_or_404(
        Job,
        pk=pk,
        company=company,
    )

    form = JobPostForm(
        request.POST or None,
        instance=job,
    )

    if request.method == 'POST' and form.is_valid():
        form.save()

        messages.success(
            request,
            'Job updated successfully!',
        )

        return redirect('company_my_jobs')

    return render(
        request,
        'company/edit_job.html',
        {
            'form': form,
            'company': company,
            'job': job,
        },
    )


@company_required
def company_my_jobs(request):
    company = get_object_or_404(
        Company,
        user=request.user,
    )

    if company.approval_status != Company.ApprovalStatus.APPROVED:
        return redirect('company_dashboard')

    jobs = Job.objects.filter(
        company=company,
    ).select_related('department')

    page_obj = Paginator(
        jobs,
        10,
    ).get_page(request.GET.get('page'))

    return render(
        request,
        'company/my_jobs.html',
        {
            'page_obj': page_obj,
            'company': company,
        },
    )


# --------------------------------------------------
# COMPANY APPLICATION MANAGEMENT
# --------------------------------------------------

@company_required
def company_applications(request):
    company = get_object_or_404(
        Company,
        user=request.user,
    )

    if company.approval_status != Company.ApprovalStatus.APPROVED:
        return redirect('company_dashboard')

    applications = Application.objects.filter(
        job__company=company,
    ).select_related(
        'job',
    ).order_by(
        '-applied_at',
    )

    page_obj = Paginator(
        applications,
        10,
    ).get_page(request.GET.get('page'))

    return render(
        request,
        'company/applications.html',
        {
            'company': company,
            'page_obj': page_obj,
        },
    )


@company_required
@require_POST
def company_update_application_status(request, pk):
    company = get_object_or_404(
        Company,
        user=request.user,
    )

    if company.approval_status != Company.ApprovalStatus.APPROVED:
        return redirect('company_dashboard')

    application = get_object_or_404(
        Application,
        pk=pk,
        job__company=company,
    )

    allowed_statuses = dict(
        Application.Status.choices
    )

    new_status = request.POST.get('status')

    if new_status not in allowed_statuses:
        messages.error(
            request,
            'Invalid application status.',
        )

    else:
        application.status = new_status

        application.save(
            update_fields=['status']
        )

        messages.success(
            request,
            'Application status updated successfully.',
        )

    return redirect('company_applications')


@company_required
def company_download_resume(request, pk):
    company = get_object_or_404(
        Company,
        user=request.user,
    )

    if company.approval_status != Company.ApprovalStatus.APPROVED:
        return redirect('company_dashboard')

    application = get_object_or_404(
        Application,
        pk=pk,
        job__company=company,
    )

    if not application.resume:
        raise Http404('Resume not found.')

    filename = Path(
        application.resume.name
    ).name

    return FileResponse(
        application.resume.open('rb'),
        as_attachment=True,
        filename=filename,
    )


@company_required
@require_POST
def company_delete_application(request, pk):
    company = get_object_or_404(
        Company,
        user=request.user,
    )

    if company.approval_status != Company.ApprovalStatus.APPROVED:
        return redirect('company_dashboard')

    application = get_object_or_404(
        Application,
        pk=pk,
        job__company=company,
    )

    resume = application.resume

    application.delete()

    if resume:
        resume.delete(save=False)

    messages.success(
        request,
        'Application deleted successfully.',
    )

    return redirect('company_applications')


# --------------------------------------------------
# ADMIN LOGIN AND DASHBOARD
# --------------------------------------------------

def hr_admin_login(request):
    if request.method == 'POST':
        form = AuthenticationForm(request, data=request.POST)

        if form.is_valid():
            user = form.get_user()

            if user.is_staff:
                # Django Admin authentication.
                # Existing Company session data is preserved by login().
                login(request, user)
                return redirect('hr_dashboard')

            messages.error(
                request,
                'You are not authorized to access the HR dashboard.'
            )
    else:
        form = AuthenticationForm(request)

    return render(
        request,
        'admin_panel/login.html',
        {'form': form}
    )


@staff_member_required(login_url='hr_admin_login')
def hr_dashboard(request):
    context = {
        'total_jobs': Job.objects.count(),
        'total_applications': Application.objects.count(),
        'total_companies': Company.objects.count(),
        'pending_companies': Company.objects.filter(
            approval_status=Company.ApprovalStatus.PENDING
        ).count(),
    }

    return render(
        request,
        'admin_panel/dashboard.html',
        context
    )


# --------------------------------------------------
# ADMIN LOGOUT
# --------------------------------------------------

@require_POST
def hr_admin_logout(request):
    if request.user.is_authenticated and request.user.is_staff:

        # Preserve Company session before Django logout flushes it.
        company_user_id = request.session.get(
            COMPANY_USER_SESSION_KEY
        )

        company_expiry = request.session.get(
            COMPANY_EXPIRY_SESSION_KEY
        )

        logout(request)

        # Restore only the Company session data.
        if company_user_id and company_expiry:
            request.session[COMPANY_USER_SESSION_KEY] = company_user_id
            request.session[COMPANY_EXPIRY_SESSION_KEY] = company_expiry

    return redirect('hr_admin_login')
