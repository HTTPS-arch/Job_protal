
from django.contrib.sitemaps import Sitemap
from django.utils import timezone
from django.urls import reverse

from .models import Job


class JobSitemap(Sitemap):
    changefreq = "weekly"
    priority = 0.8

    def items(self):
        return Job.objects.open().filter(
            slug__isnull=False
        ).exclude(slug="")
        
    def location(self, obj):
        return reverse(
            'job_detail',
            kwargs={'slug': obj.slug}
        )

    def lastmod(self, obj):
        return obj.created_at
    
class StaticViewSitemap(Sitemap):
    priority = 0.5
    changefreq = "monthly"

    def items(self):
        return ['home', 'job_list', 'contact']

    def location(self, item):
        return reverse(item)
