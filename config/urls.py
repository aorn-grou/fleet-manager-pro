from django.contrib import admin
from django.urls import path
from django.views.generic import RedirectView

from core import views

urlpatterns = [
    path("installation/", views.installation, name="installation"),
    path("connexion/", views.connexion, name="connexion"),
    path("admin/login/", views.connexion),  # remplace la page de connexion standard
    path("mot-de-passe-oublie/", views.mot_de_passe_oublie, name="mot_de_passe_oublie"),
    path("securite/question/", views.question_secrete, name="question_secrete"),
    path("admin/", admin.site.urls),
    path("", RedirectView.as_view(url="/admin/", permanent=False)),
]
