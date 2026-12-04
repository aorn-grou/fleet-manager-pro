from django.contrib import admin
from django.urls import path
from django.views.generic import RedirectView

from core.views import installation

urlpatterns = [
    path("installation/", installation, name="installation"),
    path("admin/", admin.site.urls),
    path("", RedirectView.as_view(url="/admin/", permanent=False)),
]
