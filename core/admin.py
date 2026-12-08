from django.contrib import admin

from .models import (DemandeApprobation, Departement, Document, Entreprise, JournalActivite, LotImportation,
                     ModeleRapport, Notification, Parametre, PropositionAutomatique, QuestionSecrete,
                     Prestataire, RegleAutomatisation, SequenceDocument, Societe, TentativeConnexion)

admin.site.site_header = "Fleet Manager Pro — MMT"
admin.site.site_title = "Fleet Manager Pro"
admin.site.index_title = "Gestion du parc automobile"


class AuteurMixin:
    """Renseigne automatiquement « créé par »."""

    def save_model(self, request, obj, form, change):
        if not change and hasattr(obj, "cree_par_id") and not obj.cree_par_id:
            obj.cree_par = request.user
        super().save_model(request, obj, form, change)


@admin.register(Entreprise)
class EntrepriseAdmin(admin.ModelAdmin):
    def has_add_permission(self, request):
        return not Entreprise.objects.exists()


@admin.register(Parametre)
class ParametreAdmin(admin.ModelAdmin):
    list_display = ("cle", "valeur", "description", "modifie_le")
    search_fields = ("cle", "description")


@admin.register(Departement)
class DepartementAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("nom", "code", "responsable", "actif")
    list_filter = ("actif",)
    search_fields = ("nom", "code")


@admin.register(SequenceDocument)
class SequenceAdmin(admin.ModelAdmin):
    list_display = ("code", "prefixe", "annee", "dernier_numero")
    readonly_fields = ("dernier_numero",)


@admin.register(JournalActivite)
class JournalAdmin(admin.ModelAdmin):
    list_display = ("date", "utilisateur", "action", "module", "reference")
    list_filter = ("action", "module", "date")
    search_fields = ("reference", "motif", "utilisateur__username")
    date_hierarchy = "date"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Document)
class DocumentAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("titre", "type_document", "type_objet", "date_expiration", "cree_le")
    list_filter = ("type_document",)
    search_fields = ("titre",)


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("titre", "destinataire", "priorite", "lue", "cree_le")
    list_filter = ("priorite", "lue", "categorie")


@admin.register(RegleAutomatisation)
class RegleAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("nom", "code", "active")
    list_filter = ("active",)


@admin.register(PropositionAutomatique)
class PropositionAdmin(admin.ModelAdmin):
    list_display = ("titre", "type_proposition", "statut", "nb_recalculs", "cree_le", "valide_par")
    list_filter = ("type_proposition", "statut")
    readonly_fields = ("donnees_proposees", "donnees_utilisees", "raisons", "infos_manquantes",
                       "valide_par", "decision_le", "nb_recalculs")


@admin.register(DemandeApprobation)
class ApprobationAdmin(admin.ModelAdmin):
    list_display = ("etape", "type_objet", "statut", "demandeur", "approbateur", "decision_le")
    list_filter = ("statut",)


@admin.register(ModeleRapport)
class ModeleRapportAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("nom", "type_rapport", "partage")


@admin.register(LotImportation)
class LotImportationAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("type_donnees", "statut", "nb_lignes", "nb_importees", "cree_le")
    list_filter = ("statut", "type_donnees")


@admin.register(QuestionSecrete)
class QuestionSecreteAdmin(admin.ModelAdmin):
    """Supprimer la question d'un utilisateur l'oblige à en choisir une nouvelle à sa prochaine connexion."""
    list_display = ("utilisateur", "question", "modifie_le")
    fields = ("utilisateur", "question", "modifie_le")
    readonly_fields = ("utilisateur", "question", "modifie_le")

    def has_add_permission(self, request):
        return False


@admin.register(TentativeConnexion)
class TentativeAdmin(admin.ModelAdmin):
    """Supprimer une ligne débloque immédiatement le compte."""
    list_display = ("cle", "echecs", "bloque_jusqua", "derniere")
    readonly_fields = ("cle", "echecs", "bloque_jusqua", "derniere")

    def has_add_permission(self, request):
        return False


@admin.register(Societe)
class SocieteAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("sigle", "nom", "telephone", "nif", "active")
    search_fields = ("nom", "sigle")


@admin.register(Prestataire)
class PrestataireAdmin(admin.ModelAdmin):
    list_display = ("nom", "type_prestation", "telephone", "lieu", "actif")
    list_filter = ("type_prestation", "actif")
    search_fields = ("nom", "contacts", "lieu")
