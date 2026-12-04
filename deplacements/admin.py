from django.contrib import admin

from core.admin import AuteurMixin

from .models import DemandeDeplacement, Deplacement, Passager, ReleveKilometrage, Reservation


class PassagerInline(admin.TabularInline):
    model = Passager
    extra = 1


@admin.register(DemandeDeplacement)
class DemandeAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("numero", "demandeur", "destination", "depart_prevu", "vehicule_demande", "chauffeur", "cout_estime", "statut")
    list_filter = ("statut", "departement")
    search_fields = ("numero", "destination", "lieu_depart", "motif")
    readonly_fields = ("cout_estime",)
    inlines = [PassagerInline]
    date_hierarchy = "depart_prevu"


@admin.register(Reservation)
class ReservationAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("vehicule", "chauffeur", "debut", "fin", "statut", "demande")
    list_filter = ("statut",)


@admin.register(Deplacement)
class DeplacementAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("vehicule", "chauffeur", "depart_reel", "km_depart", "km_retour", "distance_reelle", "cout", "statut")
    list_filter = ("statut",)
    readonly_fields = ("distance_reelle", "cout")
    date_hierarchy = "depart_reel"


@admin.register(ReleveKilometrage)
class ReleveAdmin(admin.ModelAdmin):
    list_display = ("vehicule", "date", "kilometrage", "source", "reference", "incoherent")
    list_filter = ("source", "incoherent")
