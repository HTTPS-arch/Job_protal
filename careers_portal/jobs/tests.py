from io import BytesIO
from pypdf import PdfWriter
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.contrib.auth import get_user_model
from .forms import CompanyRegistrationForm
from .models import Company, validate_company_document
from django.core.exceptions import ValidationError


def make_pdf_upload(name='incorporation.pdf'):
    stream = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(stream)
    return SimpleUploadedFile(name, stream.getvalue(), content_type='application/pdf')


class CompanyRegistrationValidationTests(TestCase):
    def base_data(self):
        return {
            'company_name': 'Example Private Limited',
            'email': 'hr@example.com',
            'contact_person_name': 'A Person',
            'contact_person_email': 'person@example.com',
            'phone': '+919876543210',
            'website': 'https://example.com',
            'address': 'Pune, Maharashtra, India',
            'gstin': '',
            'cin': '',
            'pan': 'ABCDE1234F',
        }

    def make_form(self, data=None, files=None):
        return CompanyRegistrationForm(data or self.base_data(), files or {'incorporation_certificate': make_pdf_upload()})

    def test_rejects_free_email_provider(self):
        data = self.base_data()
        data['email'] = 'company@gmail.com'
        data['website'] = 'https://gmail.com'
        form = self.make_form(data)
        self.assertFalse(form.is_valid())
        self.assertIn('email', form.errors)

    def test_rejects_email_website_domain_mismatch(self):
        data = self.base_data()
        data['email'] = 'hr@different.com'
        form = self.make_form(data)
        self.assertFalse(form.is_valid())
        self.assertIn('email', form.errors)

    def test_rejects_invalid_pan(self):
        data = self.base_data()
        data['pan'] = 'INVALID'
        form = self.make_form(data)
        self.assertFalse(form.is_valid())
        self.assertIn('pan', form.errors)

    def test_rejects_invalid_gstin(self):
        data = self.base_data()
        data['gstin'] = 'NOTAGSTIN'
        form = self.make_form(data)
        self.assertFalse(form.is_valid())
        self.assertIn('gstin', form.errors)

    def test_rejects_pan_that_does_not_match_gstin(self):
        data = self.base_data()
        data['gstin'] = '27AAPFU0939F1ZV'
        data['pan'] = 'ABCDE1234F'
        files = {'incorporation_certificate': make_pdf_upload(), 'gst_certificate': make_pdf_upload('gst.pdf')}
        form = self.make_form(data, files)
        self.assertFalse(form.is_valid())
        self.assertIn('pan', form.errors)

    def test_duplicate_gstin_is_rejected(self):
        user = get_user_model().objects.create_user(username='gst-owner', email='gst-owner@example.org')
        Company.objects.create(user=user, name='Existing Company', email='gst@example.org', gstin='27AAPFU0939F1ZV')
        data = self.base_data()
        data['gstin'] = '27AAPFU0939F1ZV'
        data['pan'] = 'AAPFU0939F'
        files = {'incorporation_certificate': make_pdf_upload(), 'gst_certificate': make_pdf_upload('gst.pdf')}
        form = self.make_form(data, files)
        self.assertFalse(form.is_valid())
        self.assertIn('gstin', form.errors)

    def test_rejects_invalid_pdf_upload(self):
        upload = SimpleUploadedFile('fake.pdf', b'not a pdf', content_type='application/pdf')
        with self.assertRaises(ValidationError):
            validate_company_document(upload)

    def test_duplicate_company_name_is_rejected(self):
        user = get_user_model().objects.create_user(username='old@example.org', email='old@example.org')
        Company.objects.create(user=user, name='Example Private Limited', email='old@example.org')
        form = self.make_form()
        self.assertFalse(form.is_valid())
        self.assertIn('company_name', form.errors)

    def test_duplicate_domain_is_rejected(self):
        user = get_user_model().objects.create_user(username='old@example.org', email='old@example.org')
        Company.objects.create(user=user, name='Old Example Limited', email='old@example.org', domain='example.com')
        form = self.make_form()
        self.assertFalse(form.is_valid())
        self.assertIn('email', form.errors)
