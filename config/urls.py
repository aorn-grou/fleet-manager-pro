from django.contrib import admin
from django.contrib.auth.views import LogoutView
from django.urls import include, path

from core import views

urlpatterns = [
    path("installation/", views.installation, name="installation"),
    path("connexion/", views.connexion, name="connexion"),
    path("admin/login/", views.connexion),  # remplace la page de connexion standard
    path("mot-de-passe-oublie/", views.mot_de_passe_oublie, name="mot_de_passe_oublie"),
    path("securite/question/", views.question_secrete, name="question_secrete"),
    path("deconnexion/", LogoutView.as_view(next_page="connexion"), name="deconnexion"),
    path("admin/", admin.site.urls),
    path("", include("interface.urls")),
]
