
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.sitemaps.views import sitemap
from django.http import HttpResponse
from django.urls import include, path

from jobs.sitemaps import JobSitemap, StaticViewSitemap

sitemaps = {
    'jobs': JobSitemap,
    'static': StaticViewSitemap,
}


def robots_txt(request):
    content = "\n".join([
        "User-agent: *",
        "Allow: /",
        "Disallow: /company/",
        "Disallow: /company-hr-panel/",
        "Disallow: /jobs/*/apply/",
        "Disallow: /jobs/*/thank-you/",
        "",
        f"Sitemap: {request.build_absolute_uri('/sitemap.xml')}",
    ])

    return HttpResponse(content, content_type="text/plain")


urlpatterns = [
    path('robots.txt', robots_txt, name='robots_txt'),

    path('company-hr-panel/', admin.site.urls),

    path(
        'sitemap.xml',
        sitemap,
        {'sitemaps': sitemaps},
        name='django.contrib.sitemaps.views.sitemap',
    ),

    path('', include('jobs.urls')),
]

if settings.DEBUG:
    urlpatterns += static(
        settings.MEDIA_URL,
        document_root=settings.MEDIA_ROOT
    )
