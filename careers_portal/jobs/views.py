import uuid
import razorpay

from django.http import HttpResponse, JsonResponse
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt

from .pricing import PRICING_PLANS, calculate_price
from .payment_emails import schedule_payment_documents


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
from django.core.exceptions import ValidationError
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

from .models import (
    Application,
    Company,
    EmailOTP,
    PhoneOTP,
    Job,
    Payment,
    JobCreditBalance,
    WebhookEvent,
)

from .credit_services import (
    consume_job_credits,
    award_payment_credits,
    refund_payment_credits,
)


User = get_user_model()
logger = logging.getLogger(__name__)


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

        if not company or not company.email_verified:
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
        or job.company.approval_status == Company.ApprovalStatus.VERIFIED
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
# OPTIONAL PHONE OTP
# --------------------------------------------------

def _phone_verification_available():
    return bool(getattr(settings, 'TWILIO_ACCOUNT_SID', '') and getattr(settings, 'TWILIO_AUTH_TOKEN', '') and getattr(settings, 'TWILIO_FROM_NUMBER', ''))


def _send_phone_otp(company):
    account_sid = getattr(settings, 'TWILIO_ACCOUNT_SID', '')
    auth_token = getattr(settings, 'TWILIO_AUTH_TOKEN', '')
    from_number = getattr(settings, 'TWILIO_FROM_NUMBER', '')
    if not (account_sid and auth_token and from_number):
        return False
    now = timezone.now()
    recent = PhoneOTP.objects.filter(phone=company.phone, created_at__gte=now - timedelta(minutes=10)).count()
    if recent >= 3:
        return False
    code = f'{secrets.randbelow(1_000_000):06d}'
    challenge = PhoneOTP.objects.create(
        phone=company.phone,
        code_hash=make_password(code),
        expires_at=now + timedelta(minutes=OTP_TTL_MINUTES),
    )
    data = urllib.parse.urlencode({'To': company.phone, 'From': from_number, 'Body': f'Your Avalanche Careers phone verification code is {code}. It expires in {OTP_TTL_MINUTES} minutes.'}).encode()
    credentials = (account_sid + ':' + auth_token).encode()
    import base64
    request_obj = urllib.request.Request(
        f'https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json',
        data=data,
        headers={'Authorization': 'Basic ' + base64.b64encode(credentials).decode()},
    )
    try:
        with urllib.request.urlopen(request_obj, timeout=8) as response:
            if response.status not in (200, 201):
                raise RuntimeError('SMS provider rejected the request')
    except Exception:
        challenge.locked_at = timezone.now()
        challenge.save(update_fields=['locked_at'])
        logging.getLogger(__name__).exception('Phone OTP delivery failed')
        return False
    return True


@company_required
def company_send_phone_otp(request):
    company = request.company
    if request.method != 'POST':
        return redirect('company_dashboard')
    if company.phone_verified:
        messages.info(request, 'Your phone number is already verified.')
    elif _send_phone_otp(company):
        request.session['phone_otp_company_id'] = company.pk
        messages.success(request, 'Phone verification code sent by SMS.')
        return redirect('company_verify_phone_otp')
    else:
        messages.error(request, 'SMS verification is unavailable or rate limited. Configure Twilio or try later.')
    return redirect('company_dashboard')


@company_required
def company_verify_phone_otp(request):
    from .forms import VerifyOTPForm
    company = request.company
    if request.session.get('phone_otp_company_id') != company.pk:
        return redirect('company_dashboard')
    form = VerifyOTPForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        challenge = PhoneOTP.objects.filter(phone=company.phone, consumed_at__isnull=True, locked_at__isnull=True).first()
        now = timezone.now()
        if challenge and challenge.expires_at > now and challenge.attempts < OTP_MAX_ATTEMPTS and check_password(form.cleaned_data['otp'], challenge.code_hash):
            challenge.consumed_at = now
            challenge.save(update_fields=['consumed_at'])
            company.phone_verified = True
            company.save(update_fields=['phone_verified', 'updated_at'])
            request.session.pop('phone_otp_company_id', None)
            messages.success(request, 'Phone number verified successfully.')
            return redirect('company_dashboard')
        if challenge:
            challenge.attempts += 1
            if challenge.attempts >= OTP_MAX_ATTEMPTS:
                challenge.locked_at = now
            challenge.save(update_fields=['attempts', 'locked_at'])
        messages.error(request, 'Invalid or expired phone verification code.')
    return render(request, 'company/verify_phone_otp.html', {'form': form, 'company': company})


# --------------------------------------------------
# COMPANY REGISTRATION
# --------------------------------------------------

def _registration_rate_limited(request, email=''):
    from django.core.cache import cache
    ip = _client_ip(request) or 'unknown'
    keys = [f'company-register-ip:{ip}']
    if email:
        keys.append(f'company-register-email:{email.lower()}')
    limited = False
    for key in keys:
        try:
            if cache.add(key, 1, 60 * 60):
                continue
            try:
                count = cache.incr(key)
            except ValueError:
                cache.set(key, 1, 60 * 60)
                count = 1
            if count > 5:
                limited = True
        except Exception:
            logging.getLogger(__name__).exception('Registration rate limiter failed')
            if not settings.DEBUG:
                limited = True
    return limited


def company_register(request):
    if _company_session_active(request):
        return redirect('company_dashboard')

    form = CompanyRegistrationForm(request.POST or None, request.FILES or None)
    if request.method == 'POST':
        email = request.POST.get('email', '').strip().lower()
        if _registration_rate_limited(request, email):
            messages.error(request, 'Too many registration attempts. Please try again in one hour.')
        elif not _captcha_valid(request):
            messages.error(request, 'Please complete the CAPTCHA verification.')
        elif form.is_valid():
            data = form.cleaned_data
            contact_email = data['contact_person_email']
            if User.objects.filter(email__iexact=contact_email).exists():
                form.add_error('contact_person_email', 'This email is already associated with an account.')
            else:
                try:
                    with transaction.atomic():
                        user = User.objects.create_user(
                            username=f'company_{secrets.token_hex(12)}',
                            email=contact_email,
                        )
                        user.set_unusable_password()
                        user.save(update_fields=['password'])
                        company = Company.objects.create(
                            user=user,
                            name=data['company_name'].strip(),
                            email=data['email'],
                            contact_person_name=data['contact_person_name'].strip(),
                            contact_person_email=contact_email,
                            phone=data['phone'].strip(),
                            website=data['website'],
                            domain=data['domain'],
                            address=data['address'].strip(),
                            gstin=data['gstin'],
                            cin=data['cin'],
                            pan=data['pan'],
                            gst_certificate=data.get('gst_certificate'),
                            incorporation_certificate=data['incorporation_certificate'],
                            approval_status=Company.ApprovalStatus.PENDING,
                            email_verified=False,
                        )
                except IntegrityError:
                    messages.error(request, 'A company with this email, domain, GSTIN or CIN is already registered.')
                else:
                    request.session['otp_email'] = contact_email
                    sent = _send_company_otp(request, contact_email)
                    if sent:
                        request.session['otp_requested_at'] = timezone.now().isoformat()
                        if data.get('verify_phone_now'):
                            request.session['registration_phone_company_id'] = company.pk
                        messages.success(request, 'Registration submitted. Verify the contact person email using the OTP sent to you.')
                        return redirect('company_verify_otp')
                    request.session['otp_email'] = contact_email
                    messages.error(request, 'Registration is saved, but the verification code could not be sent. Please retry from Company Login.')
                    return redirect('company_send_otp')

    return render(request, 'company/register.html', {
        'form': form,
        'turnstile_site_key': getattr(settings, 'TURNSTILE_SITE_KEY', ''),
        'phone_verification_available': _phone_verification_available(),
    })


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
                    sent = _send_company_otp(request, email)

                except Exception:
                    logging.exception("Company OTP email sending failed")
                    sent = False

                if sent:
                    request.session['otp_email'] = email
                    request.session['otp_requested_at'] = timezone.now().isoformat()
                    messages.info(request, GENERIC_OTP_MESSAGE)
                    return redirect('company_verify_otp')
                messages.error(request, 'We could not send a code. Check the email address or try again after the rate limit window.')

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

                if user:
                    company_record = Company.objects.filter(user=user, contact_person_email__iexact=email).first()
                    if company_record:
                        company_record.email_verified = True
                        company_record.save(update_fields=['email_verified', 'updated_at'])
                        user_to_login = user
                    else:
                        messages.error(
                            request,
                            'The code is invalid or expired. Request a new code.',
                        )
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
            registration_phone_company_id = request.session.pop('registration_phone_company_id', None)
            if registration_phone_company_id == user_to_login.company_profile.pk:
                if _send_phone_otp(user_to_login.company_profile):
                    request.session['phone_otp_company_id'] = user_to_login.company_profile.pk
                    return redirect('company_verify_phone_otp')
                messages.warning(request, 'Email verified. Optional SMS verification is not configured or could not be sent; you can try it later from your dashboard.')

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
            {'company': company, 'phone_verification_available': _phone_verification_available()},
        )

    if company.approval_status == Company.ApprovalStatus.REJECTED:
        return render(request, 'company/rejected.html', {'company': company})

    if company.approval_status == Company.ApprovalStatus.SUSPENDED:
        return render(request, 'company/suspended.html', {'company': company})

    if company.approval_status != Company.ApprovalStatus.VERIFIED:
        return HttpResponseForbidden(
            'Invalid company approval status.'
        )

    company_jobs = Job.objects.filter(
        company=company,
    )

    credit_balance, _ = JobCreditBalance.objects.get_or_create(
        user=request.user,
    )

    context = {
        'company': company,
        'available_credits': credit_balance.available_credits,
        'legacy_credits': credit_balance.legacy_credits,
        'total_jobs': company_jobs.count(),
        'active_jobs': company_jobs.filter(
            is_active=True,
            is_expired=False,
        ).count(),
        'total_applications': Application.objects.filter(
            job__company=company,
        ).count(),
        'recent_jobs': company_jobs.order_by('-created_at')[:5],
        'phone_verification_available': _phone_verification_available(),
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
    request.session.pop('registration_phone_company_id', None)
    request.session.pop('phone_otp_company_id', None)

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

    if company.approval_status != Company.ApprovalStatus.VERIFIED:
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

        try:
            # Job creation and credit consumption succeed or fail together.
            with transaction.atomic():
                consume_job_credits(request.user, 1)
                job.save()
        except ValidationError:
            messages.error(
                request,
                'You do not have enough job credits. Please purchase credits before posting a job.',
            )
        else:
            messages.success(
                request,
                'Your job has been posted successfully! One job credit has been used.',
            )
            return redirect('company_my_jobs')

    credit_balance, _ = JobCreditBalance.objects.get_or_create(
        user=request.user,
    )

    return render(
        request,
        'company/post_job.html',
        {
            'form': form,
            'company': company,
            'available_credits': credit_balance.available_credits,
        },
    )


@company_required
def company_edit_job(request, pk):
    company = get_object_or_404(
        Company,
        user=request.user,
    )

    if company.approval_status != Company.ApprovalStatus.VERIFIED:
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

    if company.approval_status != Company.ApprovalStatus.VERIFIED:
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

    if company.approval_status != Company.ApprovalStatus.VERIFIED:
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

    if company.approval_status != Company.ApprovalStatus.VERIFIED:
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

    if company.approval_status != Company.ApprovalStatus.VERIFIED:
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

    if company.approval_status != Company.ApprovalStatus.VERIFIED:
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
        company_session_keys = (
            COMPANY_USER_SESSION_KEY,
            COMPANY_EXPIRY_SESSION_KEY,
            'otp_email',
            'otp_requested_at',
            'registration_phone_company_id',
            'phone_otp_company_id',
        )
        preserved = {
            key: request.session.get(key)
            for key in company_session_keys
            if request.session.get(key) is not None
        }
        logout(request)
        for key, value in preserved.items():
            request.session[key] = value
    return redirect('hr_admin_login')

@company_required
def payment_plans(request):
    if request.company.approval_status != Company.ApprovalStatus.VERIFIED:
        messages.error(request, 'Your company must be approved before purchasing credits.')
        return redirect('company_dashboard')

    return render(request, 'jobs/payment.html', {
        'plans': PRICING_PLANS,
    })


@company_required
@require_POST
def create_razorpay_order(request):
    if request.company.approval_status != Company.ApprovalStatus.VERIFIED:
        return JsonResponse(
            {'error': 'Your company must be approved before purchasing credits.'},
            status=403
        )

    try:
        plan_id = request.POST.get('plan_id')

        if plan_id not in PRICING_PLANS:
            return JsonResponse(
                {'error': 'Invalid pricing plan selected.'},
                status=400
            )

        pricing = calculate_price(plan_id)
        amount = int(pricing['total_price'] * 100)

        if not settings.RAZORPAY_KEY_ID or not settings.RAZORPAY_KEY_SECRET:
            return JsonResponse(
                {'error': 'Payment gateway is not configured yet.'},
                status=503
            )

        client = razorpay.Client(
            auth=(
                settings.RAZORPAY_KEY_ID,
                settings.RAZORPAY_KEY_SECRET
            )
        )

        receipt = f"job_{plan_id}_{uuid.uuid4().hex[:12]}"

        order = client.order.create({
            'amount': amount,
            'currency': 'INR',
            'receipt': receipt,
            'notes': {
                'plan_id': plan_id,
                'plan_name': pricing['plan_name'],
                'job_credits': str(pricing['job_credits']),
                'base_price': str(pricing['base_price']),
                'gst_amount': str(pricing['gst_amount']),
            }
        })

        Payment.objects.create(
            user=request.user,
            plan_id=plan_id,
            plan_name=pricing['plan_name'],
            job_credits=pricing['job_credits'],
            razorpay_order_id=order['id'],
            amount=order['amount'],
            currency=order['currency'],
            status='created',
            credit_tracking_enabled=True,
        )

        return JsonResponse({
            'order_id': order['id'],
            'amount': order['amount'],
            'currency': order['currency'],
            'key_id': settings.RAZORPAY_KEY_ID,
            'plan_name': pricing['plan_name'],
            'base_price': str(pricing['base_price']),
            'gst_amount': str(pricing['gst_amount']),
            'total_price': str(pricing['total_price']),
            'job_credits': pricing['job_credits'],
        })

    except Exception:
        logger.exception("Razorpay order creation failed")

        return JsonResponse(
            {
                'error': 'Unable to create payment order. Please try again.'
            },
            status=500
        )


@company_required
@require_POST
def verify_razorpay_payment(request):
    if request.company.approval_status != Company.ApprovalStatus.VERIFIED:
        return JsonResponse(
            {'error': 'Your company must be approved before purchasing credits.'},
            status=403
        )

    try:
        order_id = request.POST.get('razorpay_order_id')
        payment_id = request.POST.get('razorpay_payment_id')
        signature = request.POST.get('razorpay_signature')

        if not all([order_id, payment_id, signature]):
            return JsonResponse(
                {'error': 'Missing payment verification details.'},
                status=400
            )

        if not settings.RAZORPAY_KEY_ID or not settings.RAZORPAY_KEY_SECRET:
            return JsonResponse(
                {'error': 'Payment gateway is not configured.'},
                status=503
            )

        try:
            payment_record = Payment.objects.get(
                razorpay_order_id=order_id,
                user=request.user
            )
        except Payment.DoesNotExist:
            return JsonResponse(
                {'error': 'Payment order not found.'},
                status=404
            )

        if (
            payment_record.razorpay_payment_id
            and payment_record.razorpay_payment_id != payment_id
        ):
            return JsonResponse(
                {'error': 'A different payment is already linked to this order.'},
                status=409
            )

        client = razorpay.Client(
            auth=(
                settings.RAZORPAY_KEY_ID,
                settings.RAZORPAY_KEY_SECRET
            )
        )

        client.utility.verify_payment_signature({
            'razorpay_order_id': order_id,
            'razorpay_payment_id': payment_id,
            'razorpay_signature': signature,
        })

        razorpay_payment = client.payment.fetch(payment_id)

        if razorpay_payment.get('order_id') != order_id:
            return JsonResponse(
                {'error': 'Payment does not match the selected order.'},
                status=400
            )

        if (
            razorpay_payment.get('amount') != payment_record.amount
            or razorpay_payment.get('currency') != payment_record.currency
        ):
            return JsonResponse(
                {'error': 'Payment amount or currency does not match the order.'},
                status=400
            )

        razorpay_status = razorpay_payment.get('status')

        if razorpay_status in ['created', 'pending', 'failed']:
            with transaction.atomic():
                payment_record = Payment.objects.select_for_update().get(
                    pk=payment_record.pk
                )

                if payment_record.status not in ['captured', 'refunded']:
                    payment_record.status = (
                        'failed' if razorpay_status == 'failed'
                        else 'created'
                    )

                    if razorpay_status == 'failed':
                        payment_record.failure_reason = (
                            razorpay_payment.get('error_description')
                            or razorpay_payment.get('error_reason')
                            or 'Payment failed.'
                        )

                payment_record.razorpay_payment_id = payment_id
                payment_record.payment_details = {
                    'method': razorpay_payment.get('method', ''),
                    'status': razorpay_status,
                }

                payment_record.save()

            return JsonResponse(
                {
                    'success': False,
                    'payment_status': razorpay_status,
                    'message': 'Payment is not yet captured or has failed.'
                },
                status=409
            )

        if razorpay_status not in ['authorized', 'captured']:
            return JsonResponse(
                {
                    'success': False,
                    'payment_status': razorpay_status,
                    'message': 'Payment status requires further verification.'
                },
                status=409
            )

        with transaction.atomic():
            payment_record = Payment.objects.select_for_update().get(
                pk=payment_record.pk
            )

            if (
                payment_record.razorpay_payment_id
                and payment_record.razorpay_payment_id != payment_id
            ):
                return JsonResponse(
                    {'error': 'A different payment is already linked to this order.'},
                    status=409
                )

            payment_record.razorpay_payment_id = payment_id

            # Never downgrade a captured or refunded payment.
            if payment_record.status not in ['captured', 'refunded']:
                payment_record.status = razorpay_status

            payment_record.payment_details = {
                'method': razorpay_payment.get('method', ''),
                'status': razorpay_status,
            }

            payment_record.save()

            if payment_record.status == 'captured':
                award_payment_credits(payment_record.pk)
                schedule_payment_documents(payment_record.pk)

        return JsonResponse({
            'success': True,
            'payment_status': razorpay_status,
            'message': 'Payment details verified and recorded successfully.'
        })

    except razorpay.errors.SignatureVerificationError:
        return JsonResponse(
            {'success': False, 'error': 'Invalid payment signature.'},
            status=400
        )

    except Exception:
        logger.exception("Razorpay payment verification failed")
        return JsonResponse(
            {'error': 'Unable to verify payment. Please try again.'},
            status=500
        )


@csrf_exempt
@require_POST
def razorpay_webhook(request):
    webhook_secret = settings.RAZORPAY_WEBHOOK_SECRET

    if not webhook_secret:
        return JsonResponse(
            {'error': 'Webhook is not configured.'},
            status=503
        )

    signature = request.headers.get('X-Razorpay-Signature')
    event_id = request.headers.get('X-Razorpay-Event-Id')

    if not signature:
        return JsonResponse(
            {'error': 'Missing webhook signature.'},
            status=400
        )

    if not event_id:
        return JsonResponse(
            {'error': 'Missing webhook event ID.'},
            status=400
        )

    try:
        client = razorpay.Client(
            auth=(
                settings.RAZORPAY_KEY_ID,
                settings.RAZORPAY_KEY_SECRET
            )
        )

        client.utility.verify_webhook_signature(
            request.body.decode('utf-8'),
            signature,
            webhook_secret
        )

    except razorpay.errors.SignatureVerificationError:
        return JsonResponse(
            {'error': 'Invalid webhook signature.'},
            status=400
        )

    except Exception:
        logger.exception("Razorpay webhook verification failed")
        return JsonResponse(
            {'error': 'Unable to verify webhook.'},
            status=500
        )

    try:
        payload = json.loads(request.body)
        event_type = payload.get('event', 'unknown')

    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse(
            {'error': 'Invalid webhook payload.'},
            status=400
        )

    payload_data = payload.get('payload', {})

    payment_entity = (
        payload_data.get('payment', {}).get('entity', {})
    )

    order_entity = (
        payload_data.get('order', {}).get('entity', {})
    )

    refund_entity = (
        payload_data.get('refund', {}).get('entity', {})
    )

    try:
        with transaction.atomic():

            webhook_event = WebhookEvent.objects.create(
                event_id=event_id,
                event_type=event_type,
                payload=payload
            )

            supported_events = [
                'payment.captured',
                'payment.failed',
                'payment.refunded',
                'refund.processed',
                'order.paid'
            ]

            if event_type in supported_events:

                # Handle refund.processed separately.
                if event_type == 'refund.processed':

                    refund_id = refund_entity.get('id')
                    payment_id = refund_entity.get('payment_id')

                    if not refund_id or not payment_id:
                        raise ValueError(
                            'Missing refund or payment ID.'
                        )

                    if refund_entity.get('status') != 'processed':
                        raise ValueError(
                            'Refund is not confirmed as processed.'
                        )

                    payment_record = Payment.objects.select_for_update().get(
                        razorpay_payment_id=payment_id
                    )

                    if (
                        refund_entity.get('currency')
                        and refund_entity.get('currency')
                        != payment_record.currency
                    ):
                        raise ValueError(
                            'Refund currency does not match the payment.'
                        )

                    if (
                        payment_entity.get('amount')
                        != payment_record.amount
                    ):
                        raise ValueError(
                            'Payment amount does not match the order.'
                        )

                    if (
                        payment_entity.get('currency')
                        != payment_record.currency
                    ):
                        raise ValueError(
                            'Payment currency does not match the order.'
                        )

                    amount_refunded = payment_entity.get(
                        'amount_refunded'
                    )

                    if amount_refunded is None:
                        raise ValueError(
                            'Missing cumulative refunded amount.'
                        )

                    if amount_refunded < 0:
                        raise ValueError(
                            'Invalid refunded amount.'
                        )

                    if amount_refunded > payment_record.amount:
                        raise ValueError(
                            'Refunded amount exceeds the original payment.'
                        )

                    refund_amount = refund_entity.get('amount')

                    if refund_amount is None or refund_amount <= 0:
                        raise ValueError(
                            'Invalid individual refund amount.'
                        )

                    if refund_amount > payment_record.amount:
                        raise ValueError(
                            'Individual refund exceeds the original payment.'
                        )

                    if refund_amount > amount_refunded:
                        raise ValueError(
                            'Individual refund exceeds the cumulative refunded amount.'
                        )

                    # Revoke unused credits only after a full refund.
                    if (
                        amount_refunded >= payment_record.amount
                        and payment_record.status == 'captured'
                    ):
                        payment_record.status = 'refunded'
                        payment_record.failure_reason = ''

                        payment_record.save(
                            update_fields=[
                                'status',
                                'failure_reason',
                                'updated_at'
                            ]
                        )

                        refund_payment_credits(payment_record.pk)

                else:
                    payment_id = payment_entity.get('id')
                    order_id = (
                        payment_entity.get('order_id')
                        or order_entity.get('id')
                    )

                    if not order_id or not payment_id:
                        raise ValueError(
                            'Missing payment or order ID.'
                        )

                    payment_record = Payment.objects.select_for_update().get(
                        razorpay_order_id=order_id
                    )

                    if (
                        payment_record.razorpay_payment_id
                        and payment_record.razorpay_payment_id != payment_id
                    ):
                        raise ValueError(
                            'Payment ID does not match the existing record.'
                        )

                    if payment_entity.get('amount') != payment_record.amount:
                        raise ValueError(
                            'Payment amount does not match the order.'
                        )

                    if (
                        payment_entity.get('currency')
                        != payment_record.currency
                    ):
                        raise ValueError(
                            'Payment currency does not match the order.'
                        )

                    if event_type == 'order.paid':
                        if (
                            order_entity.get('status') != 'paid'
                            or payment_entity.get('status') != 'captured'
                        ):
                            raise ValueError(
                                'Order or payment is not confirmed as paid.'
                            )

                    payment_record.razorpay_payment_id = payment_id

                    if event_type in [
                        'payment.captured',
                        'order.paid'
                    ]:

                        if payment_record.status != 'refunded':
                            payment_record.status = 'captured'
                            payment_record.failure_reason = ''

                            payment_record.save(
                                update_fields=[
                                    'status',
                                    'failure_reason',
                                    'updated_at'
                                ]
                            )

                            award_payment_credits(payment_record.pk)
                            payment_record.refresh_from_db()

                    elif event_type == 'payment.failed':

                        if payment_record.status not in [
                            'captured',
                            'refunded'
                        ]:
                            payment_record.status = 'failed'
                            payment_record.failure_reason = (
                                payment_entity.get('error_description')
                                or payment_entity.get('error_reason')
                                or 'Payment failed.'
                            )

                    elif event_type == 'payment.refunded':

                        amount_refunded = payment_entity.get(
                            'amount_refunded'
                        )

                        if amount_refunded is None:
                            raise ValueError(
                                'Missing cumulative refunded amount.'
                            )

                        if amount_refunded < 0:
                            raise ValueError(
                                'Invalid refunded amount.'
                            )

                        if amount_refunded > payment_record.amount:
                            raise ValueError(
                                'Refunded amount exceeds the original payment.'
                            )

                        if (
                            amount_refunded >= payment_record.amount
                            and payment_record.status == 'captured'
                        ):
                            payment_record.status = 'refunded'
                            payment_record.failure_reason = ''

                            payment_record.save(
                                update_fields=[
                                    'status',
                                    'failure_reason',
                                    'updated_at'
                                ]
                            )

                            refund_payment_credits(payment_record.pk)

                    payment_record.payment_details = {
                        'method': payment_entity.get('method', ''),
                        'status': payment_entity.get('status', ''),
                    }

                    payment_record.save()

                    if event_type in [
                        'payment.captured',
                        'order.paid'
                    ]:
                        if payment_record.status == 'captured':
                            schedule_payment_documents(
                                payment_record.pk
                            )

            webhook_event.processed = True
            webhook_event.save(update_fields=['processed'])

    except IntegrityError:
        return JsonResponse({
            'success': True,
            'message': 'Webhook event already received.'
        })

    except Payment.DoesNotExist:
        logger.warning(
            "Webhook received for an unknown payment or refund."
        )
        return JsonResponse(
            {'error': 'Payment record not found.'},
            status=404
        )

    except ValueError as error:
        logger.warning(
            "Invalid Razorpay webhook event: %s",
            error
        )
        return JsonResponse(
            {'error': 'Webhook payment details are invalid.'},
            status=400
        )

    except Exception:
        logger.exception(
            "Razorpay webhook processing failed"
        )
        return JsonResponse(
            {'error': 'Unable to process webhook.'},
            status=500
        )

    return JsonResponse({
        'success': True,
        'message': 'Webhook event processed successfully.'
    })
