from django.contrib import admin

from core.admin import AuteurMixin

from .models import Entretien, Incident, PlanEntretien, PoliceAssurance, TypeEntretien, VisiteTechnique


@admin.register(TypeEntretien)
class TypeEntretienAdmin(admin.ModelAdmin):
    list_display = ("nom", "intervalle_km", "intervalle_jours", "actif")


@admin.register(Entretien)
class EntretienAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("vehicule", "type_entretien", "nature", "date", "garage", "cout_total", "statut")
    list_filter = ("nature", "statut", "type_entretien", "urgence")
    search_fields = ("vehicule__immatriculation", "garage", "description")
    readonly_fields = ("cout_total",)


@admin.register(PlanEntretien)
class PlanEntretienAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("vehicule", "type_entretien", "prochaine_date", "prochain_km", "statut")
    list_filter = ("statut",)


@admin.register(VisiteTechnique)
class VisiteAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("vehicule", "date_visite", "date_prochaine", "resultat", "etat")
    list_filter = ("resultat",)


@admin.register(PoliceAssurance)
class AssuranceAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("vehicule", "compagnie", "numero_police", "date_debut", "date_expiration", "montant", "etat")
    search_fields = ("numero_police", "compagnie", "vehicule__immatriculation")


@admin.register(Incident)
class IncidentAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("numero", "date", "vehicule", "chauffeur", "type_incident", "gravite", "responsabilite", "statut")
    list_filter = ("gravite", "statut", "responsabilite")
    search_fields = ("numero", "type_incident", "description")
