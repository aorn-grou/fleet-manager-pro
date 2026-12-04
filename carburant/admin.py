from django.contrib import admin, messages
from django.core.exceptions import ValidationError

from core.admin import AuteurMixin

from . import services
from .models import AffectationCarte, CarteCarburant, DemandeRechargement, Ravitaillement, TransactionCarte


class TransactionInline(admin.TabularInline):
    model = TransactionCarte
    extra = 0
    fields = ("reference", "date", "type_operation", "montant", "sens", "solde_avant", "solde_apres")
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(CarteCarburant)
class CarteAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("numero", "fournisseur", "vehicule", "solde_actuel", "seuil_minimal", "statut")
    list_filter = ("statut", "fournisseur")
    search_fields = ("numero",)
    readonly_fields = ("solde_actuel",)
    inlines = [TransactionInline]

    def get_readonly_fields(self, request, obj=None):
        # Après création, le solde initial ne bouge plus : on passe par un ajustement.
        return ("solde_actuel", "solde_initial") if obj else ("solde_actuel",)


@admin.register(AffectationCarte)
class AffectationCarteAdmin(admin.ModelAdmin):
    list_display = ("carte", "vehicule", "debut", "fin")


@admin.register(TransactionCarte)
class TransactionAdmin(admin.ModelAdmin):
    list_display = ("reference", "date", "carte", "type_operation", "montant", "solde_avant", "solde_apres", "utilisateur")
    list_filter = ("type_operation", "carte")
    search_fields = ("reference", "carte__numero")

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Ravitaillement)
class RavitaillementAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("numero", "date", "vehicule", "chauffeur", "quantite_litres", "prix_litre", "montant", "carte", "statut")
    list_filter = ("statut", "type_carburant", "plein_complet")
    search_fields = ("numero", "numero_ticket", "vehicule__immatriculation")
    readonly_fields = ("montant", "anomalies")
    actions = ["valider"]

    @admin.action(description="Valider les ravitaillements sélectionnés")
    def valider(self, request, queryset):
        for rav in queryset.filter(statut="brouillon"):
            try:
                services.valider_ravitaillement(rav, request.user)
                self.message_user(request, f"{rav.numero} validé.")
            except ValidationError as e:
                self.message_user(request, f"{rav.numero} : " + " ".join(e.messages), messages.WARNING)


@admin.register(DemandeRechargement)
class DemandeRechargementAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("numero", "carte", "solde_au_moment", "montant_propose", "montant_valide", "statut")
    list_filter = ("statut",)
    readonly_fields = ("solde_au_moment", "seuil_minimal", "montant_propose", "calcul_explique")
    actions = ["confirmer"]

    @admin.action(description="Confirmer la recharge réelle (met à jour le solde)")
    def confirmer(self, request, queryset):
        for d in queryset:
            try:
                services.confirmer_recharge(d, request.user)
                self.message_user(request, f"{d.numero} : recharge enregistrée.")
            except ValidationError as e:
                self.message_user(request, f"{d.numero} : " + " ".join(e.messages), messages.WARNING)
