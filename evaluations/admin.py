from django.contrib import admin, messages
from django.core.exceptions import ValidationError

from core.admin import AuteurMixin

from .models import BaremeAppreciation, CritereEvaluation, Evaluation, NoteCritere


@admin.register(CritereEvaluation)
class CritereAdmin(admin.ModelAdmin):
    list_display = ("nom", "coefficient", "note_max", "actif", "ordre")
    list_editable = ("coefficient", "actif", "ordre")


@admin.register(BaremeAppreciation)
class BaremeAdmin(admin.ModelAdmin):
    list_display = ("libelle", "note_min")


class NoteInline(admin.TabularInline):
    model = NoteCritere
    extra = 0
    fields = ("critere", "note", "commentaire")


@admin.register(Evaluation)
class EvaluationAdmin(AuteurMixin, admin.ModelAdmin):
    list_display = ("numero", "date", "chauffeur", "vehicule", "frequence", "note_finale", "appreciation", "statut")
    list_filter = ("statut", "frequence")
    search_fields = ("numero", "chauffeur__nom", "chauffeur__matricule")
    readonly_fields = ("note_finale", "appreciation", "synthese_auto")
    inlines = [NoteInline]
    actions = ["valider"]

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        ev = form.instance
        if ev.statut == "brouillon":
            ev.calculer()
            ev.save(update_fields=["note_finale", "appreciation"])

    @admin.action(description="Valider les évaluations sélectionnées")
    def valider(self, request, queryset):
        if not request.user.has_perm("evaluations.valider_evaluation"):
            self.message_user(request, "Vous n'avez pas le droit de valider.", messages.ERROR)
            return
        for ev in queryset:
            try:
                ev.valider(request.user)
                self.message_user(request, f"{ev.numero} validée : {ev.note_finale}/100 ({ev.appreciation}).")
            except ValidationError as e:
                self.message_user(request, f"{ev.numero} : " + " ".join(e.messages), messages.WARNING)
