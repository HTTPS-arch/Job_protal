from django import forms
from .models import Application
from .models import Application, Job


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
    company_name = forms.CharField(
        max_length=255,
        label='Company Name',
        widget=forms.TextInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter company name'
        })
    )

    email = forms.EmailField(
        label='Company Email',
        widget=forms.EmailInput(attrs={
            'class': 'form-control',
            'placeholder': 'Enter company email'
        })
    )

    def clean_email(self):
        return self.cleaned_data['email'].strip().lower()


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
