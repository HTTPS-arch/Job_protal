from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [migrations.swappable_dependency(settings.AUTH_USER_MODEL), ('jobs', '0003_job_city_job_country_job_date_posted_and_more')]
    operations = [
        migrations.CreateModel(name='Company', fields=[('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')), ('name', models.CharField(max_length=180)), ('email', models.EmailField(max_length=254, unique=True)), ('approval_status', models.CharField(choices=[('pending', 'Pending approval'), ('approved', 'Approved'), ('rejected', 'Rejected')], default='pending', max_length=12)), ('created_at', models.DateTimeField(auto_now_add=True)), ('user', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='company_profile', to=settings.AUTH_USER_MODEL))]),
        migrations.CreateModel(name='EmailOTP', fields=[('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')), ('email', models.EmailField(db_index=True, max_length=254)), ('code_hash', models.CharField(max_length=256)), ('ip_address', models.GenericIPAddressField(blank=True, null=True)), ('created_at', models.DateTimeField(auto_now_add=True, db_index=True)), ('expires_at', models.DateTimeField()), ('attempts', models.PositiveSmallIntegerField(default=0)), ('consumed_at', models.DateTimeField(blank=True, null=True)), ('locked_at', models.DateTimeField(blank=True, null=True))], options={'ordering': ['-created_at']}),
        migrations.AddIndex(model_name='emailotp', index=models.Index(fields=['email', 'created_at'], name='jobs_emailo_email_3b2d_idx')),
    ]
