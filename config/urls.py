from django.contrib import admin
from django.contrib.auth.views import LogoutView
from django.urls import include, path

from core import views
from interface import photos, pwa

urlpatterns = [
    path("manifest.webmanifest", pwa.manifeste, name="manifeste"),
    path("sw.js", pwa.service_worker, name="service_worker"),
    path("hors-ligne/", pwa.hors_ligne, name="hors_ligne"),
    path("installation/", views.installation, name="installation"),
    path("connexion/", views.connexion, name="connexion"),
    path("admin/login/", views.connexion),  # remplace la page de connexion standard
    path("mot-de-passe-oublie/", views.mot_de_passe_oublie, name="mot_de_passe_oublie"),
    path("securite/question/", views.question_secrete, name="question_secrete"),
    path("securite/mot-de-passe/", views.changer_mot_de_passe, name="changer_mot_de_passe"),
    path("deconnexion/", LogoutView.as_view(next_page="connexion"), name="deconnexion"),
    path("admin/", admin.site.urls),
    path("documents/<path:chemin>", photos.fichier, name="fichier_media"),
    path("", include("interface.urls")),
]
