from django import forms
from .models import Application, Job, validate_company_document


class ApplicationForm(forms.ModelForm):
    class Meta:
        model = Application
        fields = [
            'full_name',
            'email',
            'phone',
            'linkedin_url',
            'portfolio_url',
            'cover_letter',
            'resume'
        ]
        labels = {
            'full_name': 'Full Name',
            'email': 'Email Address',
            'phone': 'Phone Number',
            'linkedin_url': 'LinkedIn URL (optional)',
            'portfolio_url': 'Portfolio URL (optional)',
            'cover_letter': 'Cover Letter',
            'resume': 'Upload Resume (PDF, DOC, DOCX, max 5 MB)',
        }
        widgets = {
            'cover_letter': forms.Textarea(attrs={'rows': 4})
        }

    def __init__(self, *args, job=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.job = job

        for field in self.fields.values():
            field.widget.attrs.setdefault('class', 'form-control')

        self.fields['resume'].widget.attrs['accept'] = '.pdf,.doc,.docx'

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()

        if self.job and Application.objects.filter(
            job=self.job,
            email__iexact=email
        ).exists():
            raise forms.ValidationError(
                'You have already applied for this position with this email.'
            )

        return email

class CompanyRegistrationForm(forms.Form):
    company_name = forms.CharField(max_length=180, label='Legal company name', widget=forms.TextInput(attrs={'class': 'form-control'}))
    email = forms.EmailField(label='Official company domain email', widget=forms.EmailInput(attrs={'class': 'form-control'}))
    contact_person_name = forms.CharField(max_length=150, widget=forms.TextInput(attrs={'class': 'form-control'}))
    contact_person_email = forms.EmailField(label='Contact person email (OTP will be sent here)', widget=forms.EmailInput(attrs={'class': 'form-control'}))
    phone = forms.CharField(max_length=20, widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': '+91XXXXXXXXXX'}))
    website = forms.URLField(widget=forms.URLInput(attrs={'class': 'form-control', 'placeholder': 'https://example.com'}))
    address = forms.CharField(widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 3}))
    gstin = forms.CharField(max_length=15, required=False, widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': '15-character GSTIN'}))
    cin = forms.CharField(max_length=21, required=False, widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': '21-character CIN'}))
    pan = forms.CharField(max_length=10, required=False, widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': '10-character PAN'}))
    gst_certificate = forms.FileField(required=False, validators=[validate_company_document], widget=forms.ClearableFileInput(attrs={'class': 'form-control', 'accept': '.pdf,application/pdf'}))
    incorporation_certificate = forms.FileField(required=True, validators=[validate_company_document], widget=forms.ClearableFileInput(attrs={'class': 'form-control', 'accept': '.pdf,application/pdf'}))
    verify_phone_now = forms.BooleanField(required=False, label='Verify phone by SMS OTP now', widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}))

    FREE_EMAIL_DOMAINS = {'gmail.com', 'googlemail.com', 'yahoo.com', 'yahoo.co.in', 'outlook.com', 'hotmail.com', 'live.com', 'icloud.com', 'aol.com', 'proton.me', 'protonmail.com', 'rediffmail.com'}

    def clean(self):
        import re
        from urllib.parse import urlparse
        from .models import Company
        data = super().clean()
        official = (data.get('email') or '').strip().lower()
        contact = (data.get('contact_person_email') or '').strip().lower()
        website = data.get('website') or ''
        official_domain = official.rsplit('@', 1)[-1] if '@' in official else ''
        website_domain = (urlparse(website).hostname or '').lower().removeprefix('www.')
        if official_domain in self.FREE_EMAIL_DOMAINS:
            self.add_error('email', 'Free email providers are not allowed. Use your company domain email.')
        if official_domain and website_domain and official_domain.removeprefix('www.') != website_domain:
            self.add_error('email', 'Company email domain must match the website domain.')
        if data.get('company_name') and Company.objects.filter(name_key=' '.join(data['company_name'].casefold().split())).exists():
            self.add_error('company_name', 'A registration for this company name already exists.')
        if official_domain and Company.objects.filter(domain=official_domain.removeprefix('www.')).exists():
            self.add_error('email', 'A registration already exists for this company domain.')
        gstin = (data.get('gstin') or '').strip().upper()
        cin = (data.get('cin') or '').strip().upper()
        pan = (data.get('pan') or '').strip().upper()
        if gstin and not re.fullmatch(r'[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]', gstin):
            self.add_error('gstin', 'Enter a valid 15-character GSTIN format.')
        if cin and not re.fullmatch(r'[LU][0-9]{5}[A-Z]{2}[0-9]{4}[A-Z]{3}[0-9]{6}', cin):
            self.add_error('cin', 'Enter a valid 21-character CIN format.')
        if pan and not re.fullmatch(r'[A-Z]{5}[0-9]{4}[A-Z]', pan):
            self.add_error('pan', 'Enter a valid 10-character PAN format.')
        if gstin and pan and gstin[2:12] != pan:
            self.add_error('pan', 'PAN must match the PAN embedded in the GSTIN.')
        if gstin and not data.get('gst_certificate'):
            self.add_error('gst_certificate', 'Upload the GST certificate when providing a GSTIN.')
        if gstin and Company.objects.filter(gstin=gstin).exists():
            self.add_error('gstin', 'This GSTIN is already registered.')
        if cin and Company.objects.filter(cin=cin).exists():
            self.add_error('cin', 'This CIN is already registered.')
        if official and Company.objects.filter(email__iexact=official).exists():
            self.add_error('email', 'This official email is already registered.')
        if contact and Company.objects.filter(contact_person_email__iexact=contact).exists():
            self.add_error('contact_person_email', 'This contact email is already registered.')
        data['email'] = official
        data['contact_person_email'] = contact
        data['gstin'] = gstin or None
        data['cin'] = cin or None
        data['pan'] = pan
        data['domain'] = website_domain
        return data


class EmailOTPForm(forms.Form):
    email = forms.EmailField(
        label='Email Address',
        widget=forms.EmailInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter registered company email'
        })
    )

    def clean_email(self):
        return self.cleaned_data['email'].strip().lower()


class VerifyOTPForm(forms.Form):
    otp = forms.RegexField(
        regex=r'^\d{6}$',
        label='Enter 6-digit OTP',
        error_messages={
            'invalid': 'Please enter a valid 6-digit OTP.'
        },
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter 6-digit OTP',
            'maxlength': '6',
            'inputmode': 'numeric',
            'autocomplete': 'one-time-code'
        })
    )


class JobPostForm(forms.ModelForm):

    class Meta:
        model = Job

        fields = [
            'title',
            'department',
            'location',
            'job_type',
            'experience',
            'salary_range',
            'description',
            'responsibilities',
            'requirements',
            'closing_date',
            'is_remote',
            'street_address',
            'city',
            'state',
            'postal_code',
            'country',
            'salary_min',
            'salary_max',
            'salary_currency',
            'salary_period',
        ]

        widgets = {
            'description': forms.Textarea(attrs={'rows': 5}),
            'responsibilities': forms.Textarea(attrs={'rows': 4}),
            'requirements': forms.Textarea(attrs={'rows': 4}),
            'closing_date': forms.DateInput(attrs={'type': 'date'}),
            'is_remote': forms.CheckboxInput(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        for name, field in self.fields.items():
            if name == 'is_remote':
                field.widget.attrs.setdefault('class', 'form-check-input')
            else:
                field.widget.attrs.setdefault('class', 'form-control')

        self.fields['department'].required = False
        self.fields['experience'].required = False
        self.fields['salary_range'].required = False
        self.fields['street_address'].required = False
        self.fields['postal_code'].required = False
        self.fields['salary_min'].required = False
        self.fields['salary_max'].required = False
        self.fields['salary_period'].required = False


class CandidateRegistrationForm(forms.Form):
    full_name = forms.CharField(max_length=150, widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'Your full name'}))
    email = forms.EmailField(widget=forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'you@example.com'}))
    phone = forms.CharField(max_length=20, widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': '+91XXXXXXXXXX'}))
    password = forms.CharField(min_length=8, widget=forms.PasswordInput(attrs={'class': 'form-control', 'placeholder': 'At least 8 characters'}))
    confirm_password = forms.CharField(widget=forms.PasswordInput(attrs={'class': 'form-control', 'placeholder': 'Re-enter password'}))

    def clean_email(self):
        email = self.cleaned_data['email'].strip().lower()
        from django.contrib.auth import get_user_model
        if get_user_model().objects.filter(email__iexact=email).exists():
            raise forms.ValidationError('An account with this email already exists. Please log in.')
        return email

    def clean(self):
        data = super().clean()
        if data.get('password') and data.get('confirm_password') and data['password'] != data['confirm_password']:
            self.add_error('confirm_password', 'Passwords do not match.')
        return data


class CandidateLoginForm(forms.Form):
    email = forms.EmailField(widget=forms.EmailInput(attrs={'class': 'form-control', 'placeholder': 'Email address'}))
    password = forms.CharField(widget=forms.PasswordInput(attrs={'class': 'form-control', 'placeholder': 'Password'}))


class CandidateProfileForm(forms.Form):
    full_name = forms.CharField(max_length=150, widget=forms.TextInput(attrs={'class': 'form-control'}))
    phone = forms.CharField(max_length=20, widget=forms.TextInput(attrs={'class': 'form-control'}))
    location = forms.CharField(max_length=180, required=False, widget=forms.TextInput(attrs={'class': 'form-control'}))
    headline = forms.CharField(max_length=180, required=False, widget=forms.TextInput(attrs={'class': 'form-control'}))
    highest_qualification = forms.CharField(max_length=180, required=False, widget=forms.TextInput(attrs={'class': 'form-control'}))
    skills = forms.CharField(required=False, widget=forms.Textarea(attrs={'class': 'form-control', 'rows': 3}))
    linkedin_url = forms.URLField(required=False, widget=forms.URLInput(attrs={'class': 'form-control'}))
    portfolio_url = forms.URLField(required=False, widget=forms.URLInput(attrs={'class': 'form-control'}))
