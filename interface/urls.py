from django.urls import path

from . import etat_carburant, excel, pdf, rapports, views, whatsapp

urlpatterns = [
    path("", views.tableau_de_bord, name="tableau_de_bord"),
    path("import-export/", excel.centre, name="import_export"),
    path("import-export/tout/", excel.tout_exporter, name="tout_exporter"),
    path("m/<slug:cle>/exporter/", excel.exporter, name="exporter"),
    path("m/<slug:cle>/exporter-pdf/", pdf.exporter_pdf, name="exporter_pdf"),
    path("m/<slug:cle>/importer/", excel.importer, name="importer"),
    path("m/<slug:cle>/modele-excel/", excel.modele, name="modele_excel"),
    path("dossier-parc/", rapports.dossier_parc, name="dossier_parc"),
    path("vehicules/<int:pk>/fiche-suivi/", rapports.fiche_suivi_vehicule, name="fiche_suivi"),
    path("etat-carburant/", etat_carburant.etat_carburant, name="etat_carburant"),
    path("whatsapp/", whatsapp.creer_demande, name="whatsapp"),
    path("recherche/", views.recherche, name="recherche"),
    path("recherche/api/", views.recherche_api, name="recherche_api"),
    path("assistant/", views.assistant, name="assistant"),
    path("notifications/", views.notifications, name="notifications"),
    path("notifications/<int:pk>/", views.ouvrir_notification, name="ouvrir_notification"),
    path("utilisateurs/", views.utilisateurs, name="utilisateurs"),
    path("utilisateurs/nouveau/", views.utilisateur_editer, name="utilisateur_nouveau"),
    path("utilisateurs/<int:pk>/", views.utilisateur_editer, name="utilisateur_editer"),
    path("parametres/", views.parametres, name="parametres"),
    path("societes/<int:pk>/logo/", views.logo_societe, name="logo_societe"),
    path("factures/<int:pk>/imprimer/", views.facture_imprimer, name="facture_imprimer"),
    path("m/<slug:cle>/", views.liste, name="liste"),
    path("m/<slug:cle>/nouveau/", views.editer, name="nouveau"),
    path("m/<slug:cle>/<int:pk>/", views.fiche, name="fiche"),
    path("m/<slug:cle>/<int:pk>/modifier/", views.editer, name="modifier"),
    path("m/<slug:cle>/<int:pk>/supprimer/", views.supprimer, name="supprimer"),
    path("m/<slug:cle>/<int:pk>/action/<slug:nom>/", views.action, name="action"),
]
