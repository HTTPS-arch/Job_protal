from django.db import migrations, models
import django.core.validators
import jobs.models
import jobs.storage
import django.utils.timezone


def migrate_legacy_companies(apps, schema_editor):
    Company = apps.get_model('jobs', 'Company')
    seen_domains = set()
    seen_names = set()
    for company in Company.objects.all().iterator():
        email = (company.email or '').lower()
        domain = email.rsplit('@', 1)[-1] if '@' in email else None
        name_key = ' '.join((company.name or '').casefold().split()) or None
        if domain in seen_domains:
            domain = None
        elif domain:
            seen_domains.add(domain)
        if name_key in seen_names:
            name_key = None
        elif name_key:
            seen_names.add(name_key)
        company.domain = domain
        company.name_key = name_key
        company.contact_person_email = email or None
        company.contact_person_name = company.name
        company.email_verified = True
        if company.approval_status == 'approved':
            company.approval_status = 'verified'
        company.save(update_fields=['domain', 'name_key', 'contact_person_email', 'contact_person_name', 'email_verified', 'approval_status'])


class Migration(migrations.Migration):
    dependencies = [('jobs', '0006_job_company')]

    operations = [
        migrations.AddField(model_name='company', name='name_key', field=models.CharField(blank=True, max_length=180, null=True, unique=True)),
        migrations.AddField(model_name='company', name='contact_person_name', field=models.CharField(blank=True, max_length=150)),
        migrations.AddField(model_name='company', name='contact_person_email', field=models.EmailField(blank=True, max_length=254, null=True, unique=True)),
        migrations.AddField(model_name='company', name='phone', field=models.CharField(blank=True, max_length=20, validators=[django.core.validators.RegexValidator(regex='^\\+?[0-9\\-]{10,15}$', message='Enter a valid phone number (10-15 digits, optional +).')])),
        migrations.AddField(model_name='company', name='phone_verified', field=models.BooleanField(default=False)),
        migrations.AddField(model_name='company', name='website', field=models.URLField(blank=True, max_length=255)),
        migrations.AddField(model_name='company', name='domain', field=models.CharField(blank=True, db_index=True, max_length=253, null=True, unique=True)),
        migrations.AddField(model_name='company', name='address', field=models.TextField(blank=True)),
        migrations.AddField(model_name='company', name='gstin', field=models.CharField(blank=True, max_length=15, null=True, unique=True)),
        migrations.AddField(model_name='company', name='cin', field=models.CharField(blank=True, max_length=21, null=True, unique=True)),
        migrations.AddField(model_name='company', name='pan', field=models.CharField(blank=True, max_length=10)),
        migrations.AddField(model_name='company', name='gst_certificate', field=models.FileField(blank=True, upload_to=jobs.models.company_document_path, validators=[jobs.models.validate_company_document], storage=jobs.storage.DatabaseStorage())),
        migrations.AddField(model_name='company', name='incorporation_certificate', field=models.FileField(blank=True, upload_to=jobs.models.company_document_path, validators=[jobs.models.validate_company_document], storage=jobs.storage.DatabaseStorage())),
        migrations.AddField(model_name='company', name='email_verified', field=models.BooleanField(default=False)),
        migrations.AddField(model_name='company', name='review_notes', field=models.TextField(blank=True)),
        migrations.AddField(model_name='company', name='requested_information', field=models.TextField(blank=True)),
        migrations.AddField(model_name='company', name='reviewed_at', field=models.DateTimeField(blank=True, null=True)),
        migrations.AddField(model_name='company', name='updated_at', field=models.DateTimeField(auto_now=True, default=django.utils.timezone.now), preserve_default=False),
        migrations.AlterField(model_name='company', name='approval_status', field=models.CharField(choices=[('pending', 'Pending'), ('verified', 'Verified'), ('rejected', 'Rejected'), ('suspended', 'Suspended')], db_index=True, default='pending', max_length=12)),
        migrations.RunPython(migrate_legacy_companies, migrations.RunPython.noop),
        migrations.CreateModel(name='PhoneOTP', fields=[('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')), ('phone', models.CharField(db_index=True, max_length=20)), ('code_hash', models.CharField(max_length=256)), ('created_at', models.DateTimeField(auto_now_add=True)), ('expires_at', models.DateTimeField()), ('attempts', models.PositiveSmallIntegerField(default=0)), ('consumed_at', models.DateTimeField(blank=True, null=True)), ('locked_at', models.DateTimeField(blank=True, null=True))], options={'ordering': ['-created_at']}),
    ]
