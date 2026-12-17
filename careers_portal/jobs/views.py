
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
from django.contrib.auth import get_user_model, login, logout, authenticate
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
    CandidateRegistrationForm, CandidateLoginForm, CandidateProfileForm,
)

from .models import Application, Company, EmailOTP, PhoneOTP, Job, CandidateProfile, CandidateEmailOTP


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
# CANDIDATE ACCOUNT + EMAIL VERIFICATION
# --------------------------------------------------

def candidate_register(request):
    if request.user.is_authenticated and not request.user.is_staff:
        return redirect('candidate_profile')
    form = CandidateRegistrationForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        email = form.cleaned_data['email']
        recent = CandidateEmailOTP.objects.filter(email=email, created_at__gte=timezone.now()-timedelta(minutes=10)).count()
        if recent >= 3:
            messages.error(request, 'Too many OTP requests. Please try again after 10 minutes.')
        else:
            code = f'{secrets.randbelow(1000000):06d}'
            data = {'full_name': form.cleaned_data['full_name'], 'phone': form.cleaned_data['phone'], 'password_hash': make_password(form.cleaned_data['password'])}
            CandidateEmailOTP.objects.filter(email=email, consumed_at__isnull=True).update(consumed_at=timezone.now())
            CandidateEmailOTP.objects.create(email=email, code_hash=make_password(code), registration_data=data, expires_at=timezone.now()+timedelta(minutes=5))
            try:
                send_mail('Verify your Avalanche Careers account', f'Your email verification code is {code}. It expires in 5 minutes.', settings.DEFAULT_FROM_EMAIL, [email], fail_silently=False)
            except Exception:
                logging.exception('Candidate registration OTP email failed')
                CandidateEmailOTP.objects.filter(email=email, consumed_at__isnull=True).update(consumed_at=timezone.now())
                messages.error(request, 'We could not send the verification email. Please try again later.')
            else:
                request.session['candidate_pending_email'] = email
                messages.success(request, 'A verification code has been sent to your email.')
                return redirect('candidate_verify_email')
    return render(request, 'candidate/register.html', {'form': form})

def candidate_verify_email(request):
    email = request.session.get('candidate_pending_email')
    if not email:
        return redirect('candidate_register')
    if request.method == 'POST':
        code = request.POST.get('otp', '').strip()
        challenge = CandidateEmailOTP.objects.filter(email=email, consumed_at__isnull=True).first()
        if not challenge or challenge.expires_at <= timezone.now() or challenge.attempts >= 5:
            messages.error(request, 'OTP expired or unavailable. Please register again.')
        else:
            challenge.attempts += 1
            if check_password(code, challenge.code_hash):
                data = challenge.registration_data
                try:
                    with transaction.atomic():
                        user = User.objects.create_user(username=email[:150], email=email, password=None)
                        user.password = data['password_hash']
                        user.save(update_fields=['password'])
                        CandidateProfile.objects.create(user=user, full_name=data['full_name'], phone=data['phone'], email_verified=True)
                        challenge.consumed_at = timezone.now()
                        challenge.save(update_fields=['attempts', 'consumed_at'])
                except IntegrityError:
                    messages.error(request, 'An account with this email already exists. Please log in.')
                else:
                    request.session.pop('candidate_pending_email', None)
                    login(request, user)
                    messages.success(request, 'Your email is verified and your account has been created.')
                    return redirect('candidate_profile')
            else:
                challenge.save(update_fields=['attempts'])
                messages.error(request, 'Incorrect OTP. Please try again.')
    return render(request, 'candidate/verify_email.html', {'email': email})

def candidate_login(request):
    form = CandidateLoginForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        email = form.cleaned_data['email'].strip().lower()
        user_record = User.objects.filter(email__iexact=email, is_active=True).first()
        user = authenticate(request, username=user_record.username, password=form.cleaned_data['password']) if user_record else None
        if user and hasattr(user, 'candidate_profile') and user.candidate_profile.email_verified:
            login(request, user)
            next_url = request.session.pop('candidate_next', '')
            return redirect(next_url or 'candidate_profile')
        messages.error(request, 'Invalid login details or candidate account not verified.')
    return render(request, 'candidate/login.html', {'form': form})

def candidate_profile(request):
    if not request.user.is_authenticated or request.user.is_staff:
        return redirect('candidate_login')
    profile, _ = CandidateProfile.objects.get_or_create(user=request.user, defaults={'full_name': request.user.get_full_name() or request.user.username, 'phone': '0000000000'})
    form = CandidateProfileForm(request.POST or None, initial={k: getattr(profile, k) for k in ['full_name','phone','location','headline','highest_qualification','skills','linkedin_url','portfolio_url']})
    if request.method == 'POST' and form.is_valid():
        for key, value in form.cleaned_data.items():
            setattr(profile, key, value)
        profile.save()
        messages.success(request, 'Your candidate profile has been updated.')
        return redirect('candidate_profile')
    return render(request, 'candidate/profile.html', {'form': form, 'profile': profile})

def candidate_logout(request):
    if request.method == 'POST':
        company_user_id = request.session.get(COMPANY_USER_SESSION_KEY)
        company_expiry = request.session.get(COMPANY_EXPIRY_SESSION_KEY)
        logout(request)
        if company_user_id and company_expiry:
            request.session[COMPANY_USER_SESSION_KEY] = company_user_id
            request.session[COMPANY_EXPIRY_SESSION_KEY] = company_expiry
    return redirect('home')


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
    job = get_object_or_404(Job.objects.open(), slug=slug)
    if not request.user.is_authenticated or request.user.is_staff or not hasattr(request.user, 'candidate_profile'):
        request.session['candidate_next'] = request.path
        messages.info(request, 'Please log in or create a candidate account before applying.')
        return redirect('candidate_login')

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
        profile = request.user.candidate_profile
        form = ApplicationForm(job=job, initial={'full_name': profile.full_name, 'email': request.user.email, 'phone': profile.phone, 'linkedin_url': profile.linkedin_url, 'portfolio_url': profile.portfolio_url})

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
