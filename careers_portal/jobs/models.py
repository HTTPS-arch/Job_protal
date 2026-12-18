import filetype
import uuid
import zipfile
import logging
import shutil
import subprocess
import tempfile

from pathlib import Path

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.core.files.base import ContentFile
from django.db import models
from django.urls import reverse
from django.utils import timezone
from .storage import DatabaseStorage
from django.db.models import Q
from pypdf import PdfReader


MAX_RESUME_MB = 5
MAX_RESUME_PAGES = 20

ALLOWED_RESUME_EXTENSIONS = {'pdf', 'doc', 'docx'}

BLOCKED_EXTENSIONS = {
    'docm', 'xlsm', 'exe', 'js', 'bat', 'scr',
}

phone_validator = RegexValidator(
    regex=r'^\+?[0-9\-]{10,15}$',
    message='Enter a valid phone number (10-15 digits, optional +).',
)


def validate_resume_size(file):
    if file.size > MAX_RESUME_MB * 1024 * 1024:
        raise ValidationError(
            f'Resume must be {MAX_RESUME_MB} MB or smaller.'
        )


def validate_resume_extension(file):
    extension = file.name.rsplit('.', 1)[-1].lower()

    if extension in BLOCKED_EXTENSIONS:
        raise ValidationError(
            f'{extension.upper()} files are not allowed.'
        )

    if extension not in ALLOWED_RESUME_EXTENSIONS:
        raise ValidationError(
            'Only PDF, DOC, and DOCX files are allowed.'
        )


def validate_resume_file_type(file):
    extension = file.name.rsplit('.', 1)[-1].lower()

    file.seek(0)
    header = file.read(8192)
    file.seek(0)

    if extension == 'pdf':
        if not header.startswith(b'%PDF-'):
            raise ValidationError(
                'Invalid PDF file. The file content does not match PDF format.'
            )

        detected = filetype.guess(header)

        if detected and detected.mime != 'application/pdf':
            raise ValidationError('Invalid PDF MIME type.')

        return

    if extension == 'doc':
        ole_signature = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'

        if not header.startswith(ole_signature):
            raise ValidationError(
                'Invalid DOC file. The file content does not match Word format.'
            )

        return

    if extension == 'docx':
        try:
            file.seek(0)

            with zipfile.ZipFile(file) as archive:
                names = archive.namelist()

                if (
                    'word/document.xml' not in names
                    or '[Content_Types].xml' not in names
                ):
                    raise ValidationError(
                        'Invalid DOCX file. Word document structure not found.'
                    )

        except zipfile.BadZipFile:
            raise ValidationError(
                'Invalid DOCX file. The file is not a valid ZIP document.'
            )

        finally:
            file.seek(0)

        return


def validate_resume_pdf_pages(file):
    extension = file.name.rsplit('.', 1)[-1].lower()

    if extension != 'pdf':
        return

    try:
        file.seek(0)
        reader = PdfReader(file)

        if reader.is_encrypted:
            raise ValidationError(
                'Password-protected PDFs are not allowed.'
            )

        page_count = len(reader.pages)

        if page_count > MAX_RESUME_PAGES:
            raise ValidationError(
                f'Resume cannot exceed {MAX_RESUME_PAGES} pages.'
            )

    except ValidationError:
        raise

    except Exception:
        raise ValidationError(
            'Unable to read this PDF. Please upload a valid PDF file.'
        )

    finally:
        file.seek(0)


def resume_upload_path(instance, filename):
    ext = Path(filename).suffix.lower()
    now = timezone.now()
    return f'resumes/{now:%Y}/{now:%m}/{uuid.uuid4().hex}{ext}'


logger = logging.getLogger(__name__)


def compress_resume_pdf(uploaded_file):
    if Path(uploaded_file.name).suffix.lower() != '.pdf':
        return None

    gs_executable = (
        shutil.which('gswin64c')
        or shutil.which('gs')
        or r'C:\Program Files\gs\gs10.08.0\bin\gswin64c.exe'
    )

    if not gs_executable:
        logger.warning('Ghostscript not found. Original PDF will be saved.')
        return None

    uploaded_file.seek(0)
    original_data = uploaded_file.read()
    uploaded_file.seek(0)

    try:
        with tempfile.TemporaryDirectory() as temp_dir:
            input_path = Path(temp_dir) / 'original.pdf'
            output_path = Path(temp_dir) / 'compressed.pdf'

            input_path.write_bytes(original_data)

            result = subprocess.run(
                [
                    gs_executable,
                    '-sDEVICE=pdfwrite',
                    '-dCompatibilityLevel=1.4',
                    '-dPDFSETTINGS=/ebook',
                    '-dNOPAUSE',
                    '-dQUIET',
                    '-dBATCH',
                    '-dSAFER',
                    f'-sOutputFile={output_path}',
                    str(input_path),
                ],
                capture_output=True,
                text=True,
                timeout=90,
                check=False,
            )

            if result.returncode != 0 or not output_path.exists():
                print('GHOSTSCRIPT ERROR:', result.stderr)
                print('GHOSTSCRIPT RETURN CODE:', result.returncode)
                return None

            compressed_data = output_path.read_bytes()

            print('Original PDF size:', len(original_data))
            print('Compressed PDF size:', len(compressed_data))

            if len(compressed_data) >= len(original_data):
                return None

            logger.info(
                'Resume compressed: %s bytes -> %s bytes',
                len(original_data),
                len(compressed_data),
            )

            return compressed_data

    except (OSError, subprocess.TimeoutExpired) as error:
        logger.exception('Resume compression error: %s', error)
        return None



MAX_COMPANY_DOCUMENT_MB = 5
MAX_COMPANY_DOCUMENT_PAGES = 30

def validate_company_document(file):
    if file.size > MAX_COMPANY_DOCUMENT_MB * 1024 * 1024:
        raise ValidationError(f'Each verification document must be {MAX_COMPANY_DOCUMENT_MB} MB or smaller.')
    if Path(file.name).suffix.lower() != '.pdf':
        raise ValidationError('Verification documents must be PDF files.')
    try:
        file.seek(0)
        header = file.read(8)
        if not header.startswith(b'%PDF-'):
            raise ValidationError('The uploaded file is not a valid PDF.')
        file.seek(0)
        file.seek(0, 2)
        file_size = file.tell()
        if file_size < 100:
            raise ValidationError('PDF document is empty or incomplete.')
        file.seek(max(0, file_size - 2048))
        if b'%%EOF' not in file.read():
            raise ValidationError('PDF document is incomplete or corrupted.')
        file.seek(0)
        detected = filetype.guess(file.read(8192))
        if detected and detected.mime != 'application/pdf':
            raise ValidationError('Uploaded file content is not a PDF document.')
        file.seek(0)
        reader = PdfReader(file)
        if reader.is_encrypted:
            raise ValidationError('Password-protected PDF documents are not allowed.')
        if len(reader.pages) > MAX_COMPANY_DOCUMENT_PAGES:
            raise ValidationError(f'Document cannot exceed {MAX_COMPANY_DOCUMENT_PAGES} pages.')
    except ValidationError:
        raise
    except Exception:
        raise ValidationError('Unable to read this PDF. Upload a valid PDF document.')
    finally:
        file.seek(0)

def company_document_path(instance, filename):
    ext = Path(filename).suffix.lower()
    return f'company-verification/{instance.pk or "new"}/{uuid.uuid4().hex}{ext}'


class Department(models.Model):
    name = models.CharField(max_length=100, unique=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name



class JobQuerySet(models.QuerySet):
    def open(self):
        return self.filter(
            is_active=True,
            is_expired=False,
            closing_date__gte=timezone.localdate(),
        ).filter(
            Q(company__isnull=True) |
            Q(company__approval_status='verified')
        )

    def expire_due(self):
        today = timezone.localdate()

        return self.filter(
            is_active=True,
            closing_date__lt=today,
        ).update(
            is_active=False,
            is_expired=True,
        )



class Job(models.Model):

    class JobType(models.TextChoices):
        FULL_TIME = 'full_time', 'Full-time'
        PART_TIME = 'part_time', 'Part-time'
        CONTRACT = 'contract', 'Contract'
        INTERNSHIP = 'internship', 'Internship'

    class SalaryPeriod(models.TextChoices):
        HOUR = 'HOUR', 'Per Hour'
        DAY = 'DAY', 'Per Day'
        WEEK = 'WEEK', 'Per Week'
        MONTH = 'MONTH', 'Per Month'
        YEAR = 'YEAR', 'Per Year'

    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True)

    department = models.ForeignKey(
        Department,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='jobs',
    )
    company = models.ForeignKey(
    'Company',
    on_delete=models.SET_NULL,
    null=True,
    blank=True,
    related_name='jobs',
)

    location = models.CharField(max_length=150)

    job_type = models.CharField(
        max_length=20,
        choices=JobType.choices,
        default=JobType.FULL_TIME,
    )

    experience = models.CharField(
        max_length=100,
        blank=True,
        help_text='e.g. 0-2 years',
    )

    salary_range = models.CharField(max_length=100, blank=True)

    description = models.TextField()
    responsibilities = models.TextField()
    requirements = models.TextField()

    closing_date = models.DateField()

    job_code = models.CharField(
        max_length=20,
        unique=True,
        blank=True,
    )

    date_posted = models.DateField(
        null=True,
        blank=True,
    )

    street_address = models.CharField(max_length=255, blank=True)
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    postal_code = models.CharField(max_length=20, blank=True)

    country = models.CharField(
        max_length=2,
        default='IN',
        blank=True,
        help_text='ISO country code, e.g. IN',
    )

    salary_min = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )

    salary_max = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
    )

    salary_currency = models.CharField(
        max_length=3,
        default='INR',
        blank=True,
    )

    salary_period = models.CharField(
        max_length=10,
        choices=SalaryPeriod.choices,
        blank=True,
    )

    is_remote = models.BooleanField(default=False)

    direct_apply = models.BooleanField(
        default=True,
        editable=False,
    )

    is_active = models.BooleanField(default=True)
    is_expired = models.BooleanField(default=False)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = JobQuerySet.as_manager()

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.title

    def clean(self):
        super().clean()

        errors = {}

        if not self.is_remote:
            if not self.city:
                errors['city'] = 'City is required for on-site jobs.'

            if not self.state:
                errors['state'] = 'State is required for on-site jobs.'

            if not self.country:
                errors['country'] = 'Country is required for on-site jobs.'

        if (
            self.closing_date
            and self.closing_date < timezone.localdate()
            and not self.is_expired
        ):
            errors['closing_date'] = (
                'Closing date cannot be in the past.'
            )

        if (
            self.salary_min is not None
            and self.salary_max is not None
            and self.salary_max < self.salary_min
        ):
            errors['salary_max'] = (
                'Maximum salary cannot be less than minimum salary.'
            )

        if errors:
            raise ValidationError(errors)

    @property
    def is_open(self):
        return (
            self.is_active
            and not self.is_expired
            and self.closing_date >= timezone.localdate()
        )

    def save(self, *args, **kwargs):
        today = timezone.localdate()

        if self.is_active and not self.date_posted:
            self.date_posted = today

        if self.closing_date and self.closing_date < today:
            self.is_expired = True
            self.is_active = False

        if not self.is_active:
            self.is_expired = True

        self.direct_apply = True

        super().save(*args, **kwargs)

        if not self.job_code:
            self.job_code = f'JOB-{1000 + self.pk}'

            type(self).objects.filter(pk=self.pk).update(
                job_code=self.job_code
            )

    def get_absolute_url(self):
        return reverse('job_detail', kwargs={'slug': self.slug})


class Application(models.Model):

    class Status(models.TextChoices):
        NEW = 'new', 'New'
        REVIEWED = 'reviewed', 'Reviewed'
        SHORTLISTED = 'shortlisted', 'Shortlisted'
        INTERVIEW = 'interview', 'Interview'
        OFFERED = 'offered', 'Offered'
        REJECTED = 'rejected', 'Rejected'

    job = models.ForeignKey(
        Job,
        on_delete=models.CASCADE,
        related_name='applications',
    )

    full_name = models.CharField(max_length=150)
    email = models.EmailField()

    phone = models.CharField(
        max_length=20,
        validators=[phone_validator],
    )

    linkedin_url = models.URLField(blank=True)
    portfolio_url = models.URLField(blank=True)
    cover_letter = models.TextField(blank=True)

    resume = models.FileField(
        upload_to=resume_upload_path,
        validators=[
            validate_resume_extension,
            validate_resume_size,
            validate_resume_file_type,
            validate_resume_pdf_pages,
        ],
    )

    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.NEW,
    )

    internal_notes = models.TextField(blank=True)
    applied_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-applied_at']
        constraints = [
            models.UniqueConstraint(
                fields=['job', 'email'],
                name='unique_application_per_job_email',
            ),
        ]

    def save(self, *args, **kwargs):
        self.email = self.email.strip().lower()

        if (
            self.resume
            and not self.resume._committed
            and Path(self.resume.name).suffix.lower() == '.pdf'
        ):
            compressed_data = compress_resume_pdf(self.resume)

            if compressed_data:
                original_name = Path(self.resume.name).name
                self.resume = ContentFile(
                    compressed_data,
                    name=original_name,
                )

        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.full_name} → {self.job.title}'


class StoredFile(models.Model):
    name = models.CharField(max_length=255, unique=True)
    content = models.BinaryField()

    def __str__(self):
        return self.name


class Company(models.Model):
    class ApprovalStatus(models.TextChoices):
        PENDING = 'pending', 'Pending'
        VERIFIED = 'verified', 'Verified'
        REJECTED = 'rejected', 'Rejected'
        SUSPENDED = 'suspended', 'Suspended'

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='company_profile')
    name = models.CharField(max_length=180)
    name_key = models.CharField(max_length=180, unique=True, null=True, blank=True)
    email = models.EmailField(unique=True)
    contact_person_name = models.CharField(max_length=150, blank=True)
    contact_person_email = models.EmailField(unique=True, null=True, blank=True)
    phone = models.CharField(max_length=20, validators=[phone_validator], blank=True)
    phone_verified = models.BooleanField(default=False)
    website = models.URLField(max_length=255, blank=True)
    domain = models.CharField(max_length=253, unique=True, db_index=True, null=True, blank=True)
    address = models.TextField(blank=True)
    gstin = models.CharField(max_length=15, blank=True, null=True, unique=True)
    cin = models.CharField(max_length=21, blank=True, null=True, unique=True)
    pan = models.CharField(max_length=10, blank=True)
    gst_certificate = models.FileField(upload_to=company_document_path, storage=DatabaseStorage(), validators=[validate_company_document], blank=True)
    incorporation_certificate = models.FileField(upload_to=company_document_path, storage=DatabaseStorage(), validators=[validate_company_document], blank=True)
    email_verified = models.BooleanField(default=False)
    approval_status = models.CharField(max_length=12, choices=ApprovalStatus.choices, default=ApprovalStatus.PENDING, db_index=True)
    review_notes = models.TextField(blank=True)
    requested_information = models.TextField(blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        self.name_key = ' '.join(self.name.casefold().split())
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.name} ({self.email})'


class PhoneOTP(models.Model):
    phone = models.CharField(max_length=20, db_index=True)
    code_hash = models.CharField(max_length=256)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    consumed_at = models.DateTimeField(null=True, blank=True)
    locked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'Phone OTP for {self.phone}'


class EmailOTP(models.Model):
    email = models.EmailField(db_index=True)
    code_hash = models.CharField(max_length=256)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    expires_at = models.DateTimeField()
    attempts = models.PositiveSmallIntegerField(default=0)
    consumed_at = models.DateTimeField(null=True, blank=True)
    locked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [models.Index(fields=['email', 'created_at'])]

    def __str__(self):
        return f'OTP for {self.email} at {self.created_at:%Y-%m-%d %H:%M}'
class WebhookEvent(models.Model):
    event_id = models.CharField(max_length=255, unique=True)
    event_type = models.CharField(max_length=100)
    payload = models.JSONField(default=dict)
    received_at = models.DateTimeField(auto_now_add=True)
    processed = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.event_type} - {self.event_id}"


class Payment(models.Model):
    STATUS_CHOICES = [
        ('created', 'Created'),
        ('authorized', 'Authorized'),
        ('captured', 'Captured'),
        ('failed', 'Failed'),
        ('refunded', 'Refunded'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='payments'
    )
    plan_id = models.CharField(max_length=50)
    plan_name = models.CharField(max_length=100)
    job_credits = models.PositiveIntegerField()
    credits_awarded = models.BooleanField(default=False)
    razorpay_order_id = models.CharField(max_length=100, unique=True)
    credits_consumed = models.PositiveIntegerField(default=0)
    credits_revoked = models.PositiveIntegerField(default=0)
    credit_tracking_enabled = models.BooleanField(default=False)
    razorpay_payment_id = models.CharField(
        max_length=100, unique=True, null=True, blank=True
    )
    amount = models.PositiveIntegerField(help_text='Total amount in paise')
    currency = models.CharField(max_length=10, default='INR')
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default='created'
    )
    failure_reason = models.TextField(blank=True)
    payment_details = models.JSONField(default=dict, blank=True)

    invoice_file = models.FileField(
        upload_to='payment_documents/invoices/',
        blank=True,
        null=True
    )

    receipt_file = models.FileField(
        upload_to='payment_documents/receipts/',
        blank=True,
        null=True
    )

    documents_email_sent = models.BooleanField(default=False)

    documents_email_processing = models.BooleanField(default=False)
    documents_email_started_at = models.DateTimeField(
        null=True,
        blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.plan_name} - {self.razorpay_order_id}"


class JobCreditBalance(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="job_credit_balance"
    )
    available_credits = models.PositiveIntegerField(default=0)
    legacy_credits = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user} - {self.available_credits} credits"
