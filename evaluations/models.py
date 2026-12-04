"""
Évaluation des chauffeurs.
Note finale /100 = Σ(note × coefficient) ÷ Σ(note max × coefficient) × 100.
Les coefficients et notes max sont copiés dans chaque note (valeurs historiques).
"""
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.utils import timezone

from core.models import Horodatage, JournalActivite, SequenceDocument
from parc.models import AffectationChauffeur, Chauffeur, Vehicule


class CritereEvaluation(models.Model):
    nom = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    coefficient = models.DecimalField(max_digits=4, decimal_places=2, default=1, validators=[MinValueValidator(Decimal("0.01"))])
    note_max = models.PositiveSmallIntegerField("note maximale", default=5)
    actif = models.BooleanField(default=True)
    ordre = models.PositiveSmallIntegerField(default=0)

    class Meta:
        verbose_name = "critère d'évaluation"
        verbose_name_plural = "critères d'évaluation"
        ordering = ["ordre", "nom"]

    def __str__(self):
        return self.nom


class BaremeAppreciation(models.Model):
    libelle = models.CharField("appréciation", max_length=60)
    note_min = models.DecimalField("à partir de (/100)", max_digits=5, decimal_places=2, unique=True)

    class Meta:
        verbose_name = "barème d'appréciation"
        verbose_name_plural = "barèmes d'appréciation"
        ordering = ["-note_min"]

    def __str__(self):
        return f"{self.libelle} (≥ {self.note_min})"

    @classmethod
    def pour(cls, note):
        b = cls.objects.filter(note_min__lte=note).order_by("-note_min").first()
        return b.libelle if b else ""


class Evaluation(Horodatage):
    FREQUENCES = [("deplacement", "Après un déplacement"), ("hebdomadaire", "Hebdomadaire"), ("mensuelle", "Mensuelle"),
                  ("trimestrielle", "Trimestrielle"), ("annuelle", "Annuelle"), ("personnalisee", "Période personnalisée")]
    STATUTS = [("brouillon", "Brouillon"), ("validee", "Validée"), ("annulee", "Annulée")]

    numero = models.CharField("numéro", max_length=30, unique=True, editable=False)
    date = models.DateField(default=timezone.localdate)
    chauffeur = models.ForeignKey(Chauffeur, verbose_name="chauffeur évalué", on_delete=models.PROTECT, related_name="evaluations")
    vehicule = models.ForeignKey(Vehicule, verbose_name="véhicule concerné", null=True, blank=True, on_delete=models.SET_NULL)
    affectation = models.ForeignKey(AffectationChauffeur, null=True, blank=True, on_delete=models.SET_NULL)
    deplacement = models.ForeignKey("deplacements.Deplacement", null=True, blank=True, on_delete=models.SET_NULL)
    frequence = models.CharField("fréquence", max_length=15, choices=FREQUENCES, default="mensuelle")
    periode_debut = models.DateField("période du", null=True, blank=True)
    periode_fin = models.DateField("au", null=True, blank=True)
    evaluateur = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name="évaluateur", on_delete=models.PROTECT, related_name="+")
    commentaires = models.TextField(blank=True)
    points_forts = models.TextField(blank=True)
    points_a_ameliorer = models.TextField("points à améliorer", blank=True)
    recommandations = models.TextField(blank=True)
    plan_amelioration = models.TextField("plan d'amélioration", blank=True)
    synthese_auto = models.TextField("synthèse automatique (brouillon)", blank=True, editable=False)
    donnees_utilisees = models.JSONField(default=dict, blank=True, editable=False)
    note_finale = models.DecimalField("note finale /100", max_digits=5, decimal_places=2, null=True, blank=True, editable=False)
    appreciation = models.CharField(max_length=60, blank=True, editable=False)
    statut = models.CharField(max_length=10, choices=STATUTS, default="brouillon", db_index=True)
    valide_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False)
    valide_le = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "évaluation"
        ordering = ["-date"]
        permissions = [("valider_evaluation", "Peut valider une évaluation")]

    def __str__(self):
        return f"{self.numero} — {self.chauffeur}"

    def save(self, *args, **kwargs):
        if not self.numero:
            self.numero = SequenceDocument.prochain("evaluation")
        super().save(*args, **kwargs)

    def calculer(self):
        obtenu = maximum = Decimal("0")
        for n in self.notes.all():
            obtenu += n.note * n.coefficient
            maximum += n.note_max * n.coefficient
        if maximum == 0:
            self.note_finale, self.appreciation = None, ""
        else:
            self.note_finale = (obtenu / maximum * 100).quantize(Decimal("0.01"), ROUND_HALF_UP)
            self.appreciation = BaremeAppreciation.pour(self.note_finale)
        return self.note_finale

    def valider(self, utilisateur):
        if self.statut != "brouillon":
            raise ValidationError("Seule une évaluation en brouillon peut être validée.")
        if not self.notes.exists():
            raise ValidationError("Saisissez au moins une note avant de valider.")
        with transaction.atomic():
            self.calculer()
            self.statut, self.valide_par, self.valide_le = "validee", utilisateur, timezone.now()
            self.save()
            JournalActivite.ecrire("validation", self, utilisateur, module="evaluations",
                                   nouvelle={"note_finale": str(self.note_finale), "appreciation": self.appreciation})


class NoteCritere(models.Model):
    evaluation = models.ForeignKey(Evaluation, on_delete=models.CASCADE, related_name="notes")
    critere = models.ForeignKey(CritereEvaluation, verbose_name="critère", on_delete=models.PROTECT)
    note = models.DecimalField(max_digits=4, decimal_places=1, validators=[MinValueValidator(0)])
    coefficient = models.DecimalField(max_digits=4, decimal_places=2, blank=True, editable=False)
    note_max = models.PositiveSmallIntegerField(blank=True, editable=False)
    commentaire = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = "note"
        constraints = [models.UniqueConstraint(fields=["evaluation", "critere"], name="une_note_par_critere")]

    def __str__(self):
        return f"{self.critere} : {self.note}/{self.note_max}"

    def clean(self):
        maxi = self.note_max or (self.critere.note_max if self.critere_id else 5)
        if self.note is not None and self.note > maxi:
            raise ValidationError({"note": f"La note ne peut pas dépasser {maxi}."})
        if self.evaluation_id and self.evaluation.statut != "brouillon":
            raise ValidationError("Évaluation validée : utilisez une procédure de rectification.")

    def save(self, *args, **kwargs):
        if self.coefficient is None:
            self.coefficient = self.critere.coefficient
        if self.note_max is None:
            self.note_max = self.critere.note_max
        super().save(*args, **kwargs)
