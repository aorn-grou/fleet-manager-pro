from django.contrib import admin

from core.admin import AuteurMixin

from .models import (AffectationChauffeur, CategoriePermis, CategorieVehicule, Chauffeur, DisponibiliteChauffeur,
                     TypeCarburant, Vehicule)

admin.site.register(CategoriePermis)
admin.site.register(TypeCarburant)


@admin.register(CategorieVehicule)
class CategorieVehiculeAdmin(admin.ModelAdmin):
    list_display = ("nom", "tarif_km", "permis_requis")


class AffectationInline(admin.TabularInline):
    model = AffectationChauffeur
    fk_name = "vehicule"
    extra = 0
    fields = ("numero", "chauffeur", "type_affectation", "debut", "fin", "statut")
    readonly_fields = fields
    can_delete = False
    verbose_name_plural = "historique des affectations"

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Vehicule)
class VehiculeAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("immatriculation", "marque", "modele", "categorie", "statut", "km_actuel", "chauffeur_principal", "departement")
    list_filter = ("statut", "categorie", "type_carburant", "departement")
    search_fields = ("immatriculation", "code", "marque", "modele", "numero_chassis")
    autocomplete_fields = ("chauffeur_principal", "chauffeur_remplacant")
    inlines = [AffectationInline]


@admin.register(Chauffeur)
class ChauffeurAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("matricule", "nom", "prenom", "telephone", "statut", "date_expiration_permis", "departement")
    list_filter = ("statut", "categories_permis", "departement")
    search_fields = ("matricule", "nom", "prenom", "numero_permis", "telephone")
    filter_horizontal = ("categories_permis",)


@admin.register(AffectationChauffeur)
class AffectationAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("numero", "chauffeur", "vehicule", "type_affectation", "debut", "fin", "statut")
    list_filter = ("type_affectation", "statut")
    search_fields = ("numero", "chauffeur__nom", "vehicule__immatriculation")
    autocomplete_fields = ("chauffeur", "vehicule")
    date_hierarchy = "debut"


@admin.register(DisponibiliteChauffeur)
class DisponibiliteAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("chauffeur", "type_indisponibilite", "debut", "fin")
    list_filter = ("type_indisponibilite",)
