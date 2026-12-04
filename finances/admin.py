from django.contrib import admin, messages
from django.core.exceptions import ValidationError

from core.admin import AuteurMixin

from .models import CategorieDepense, Client, Depense, Facture, LigneFacture, ModePaiement, Paiement, Taxe

admin.site.register(ModePaiement)
admin.site.register(Taxe)
admin.site.register(CategorieDepense)


@admin.register(Client)
class ClientAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("nom", "contact", "telephone", "email", "actif")
    search_fields = ("nom", "contact", "nif")


class LigneInline(admin.TabularInline):
    model = LigneFacture
    extra = 1
    fields = ("description", "deplacement", "quantite", "prix_unitaire", "montant")
    readonly_fields = ("montant",)


class PaiementInline(admin.TabularInline):
    model = Paiement
    extra = 0
    fields = ("reference", "date", "montant", "mode", "statut")
    readonly_fields = ("reference",)


@admin.register(Facture)
class FactureAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("__str__", "date", "client", "total", "montant_paye", "reste_a_payer", "statut")
    list_filter = ("statut", "est_avoir")
    search_fields = ("numero", "client__nom")
    readonly_fields = ("numero", "montant_ht", "taux_taxe", "montant_taxe", "total", "montant_paye")
    inlines = [LigneInline, PaiementInline]
    actions = ["valider"]

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        f = form.instance
        if f.statut == "brouillon":
            f.recalculer()
            f.save()

    @admin.action(description="Valider définitivement (attribue le numéro)")
    def valider(self, request, queryset):
        if not request.user.has_perm("finances.valider_facture"):
            self.message_user(request, "Vous n'avez pas le droit de valider les factures.", messages.ERROR)
            return
        for f in queryset:
            try:
                f.valider(request.user)
                self.message_user(request, f"Facture {f.numero} validée.")
            except ValidationError as e:
                self.message_user(request, " ".join(e.messages), messages.WARNING)


@admin.register(Paiement)
class PaiementAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("reference", "date", "facture", "montant", "mode", "statut")
    list_filter = ("statut", "mode")


@admin.register(Depense)
class DepenseAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("date", "categorie", "vehicule", "montant", "fournisseur", "source")
    list_filter = ("categorie", "source")
    search_fields = ("vehicule__immatriculation", "fournisseur")
    date_hierarchy = "date"
