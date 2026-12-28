"""Entretiens, réparations, incidents, visites techniques, assurances."""
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.models import Horodatage, Parametre, SequenceDocument
from parc.models import Chauffeur, Vehicule

ARGENT = dict(max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(Decimal("0"))])


class TypeEntretien(models.Model):
    nom = models.CharField(max_length=80, unique=True)
    intervalle_km = models.PositiveIntegerField("tous les … km", null=True, blank=True)
    intervalle_jours = models.PositiveIntegerField("tous les … jours", null=True, blank=True)
    actif = models.BooleanField(default=True)

    class Meta:
        verbose_name = "type d'entretien"
        verbose_name_plural = "types d'entretien"
        ordering = ["nom"]

    def __str__(self):
        return self.nom


class Entretien(Horodatage):
    NATURES = [("preventif", "Entretien préventif"), ("correctif", "Entretien curatif")]
    URGENCES = [("faible", "Faible"), ("normale", "Normale"), ("haute", "Haute"), ("critique", "Critique")]
    STATUTS = [("programme", "Programmé"), ("en_cours", "En cours (véhicule au garage)"),
               ("termine", "Terminé"), ("annule", "Annulé")]

    vehicule = models.ForeignKey(Vehicule, on_delete=models.PROTECT, related_name="entretiens")
    signale_par = models.ForeignKey(Chauffeur, verbose_name="signalé par", null=True, blank=True, on_delete=models.SET_NULL)
    nature = models.CharField(max_length=10, choices=NATURES, default="preventif")
    type_entretien = models.ForeignKey(TypeEntretien, verbose_name="type", on_delete=models.PROTECT)
    date = models.DateField(default=timezone.localdate)
    kilometrage = models.PositiveIntegerField(null=True, blank=True)
    description = models.TextField(blank=True)
    urgence = models.CharField("niveau d'urgence", max_length=10, choices=URGENCES, default="normale")
    garage = models.CharField("garage ou prestataire", max_length=150, blank=True)
    date_entree = models.DateField("date d'entrée", null=True, blank=True)
    sortie_prevue = models.DateField("sortie prévue", null=True, blank=True)
    sortie_reelle = models.DateField("sortie réelle", null=True, blank=True)
    pieces_remplacees = models.TextField("pièces remplacées", blank=True)
    cout_pieces = models.DecimalField("coût des pièces", **ARGENT)
    cout_main_oeuvre = models.DecimalField("coût de la main-d'œuvre", **ARGENT)
    autres_frais = models.DecimalField(**ARGENT)
    cout_total = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False)
    immobilise = models.BooleanField("véhicule immobilisé pendant l'intervention", default=True)
    statut = models.CharField(max_length=10, choices=STATUTS, default="programme", db_index=True)
    observations = models.TextField(blank=True)

    class Meta:
        verbose_name = "entretien / réparation"
        verbose_name_plural = "entretiens et réparations"
        ordering = ["-date"]

    def __str__(self):
        return f"{self.type_entretien} — {self.vehicule.immatriculation} ({self.date:%d/%m/%Y})"

    def clean(self):
        if self.sortie_reelle and self.date_entree and self.sortie_reelle < self.date_entree:
            raise ValidationError({"sortie_reelle": "La sortie ne peut pas précéder l'entrée."})

    def save(self, *args, **kwargs):
        self.cout_total = (self.cout_pieces or 0) + (self.cout_main_oeuvre or 0) + (self.autres_frais or 0)
        super().save(*args, **kwargs)
        v = self.vehicule
        if self.statut == "en_cours" and self.immobilise and v.statut in ("disponible", "reserve"):
            v.statut = "en_reparation"
            v.save(update_fields=["statut", "modifie_le"])
        elif self.statut in ("termine", "annule") and v.statut == "en_reparation" and not v.entretiens.filter(statut="en_cours", immobilise=True).exists():
            v.statut = "disponible"
            if self.kilometrage and self.kilometrage > v.km_actuel:
                v.km_actuel = self.kilometrage
            v.save(update_fields=["statut", "km_actuel", "modifie_le"])


class PlanEntretien(Horodatage):
    STATUTS = [("propose", "Proposé (brouillon)"), ("programme", "Programmé"), ("fait", "Réalisé"), ("annule", "Annulé")]

    vehicule = models.ForeignKey(Vehicule, on_delete=models.CASCADE, related_name="plans_entretien")
    type_entretien = models.ForeignKey(TypeEntretien, on_delete=models.PROTECT)
    prochaine_date = models.DateField(null=True, blank=True)
    prochain_km = models.PositiveIntegerField(null=True, blank=True)
    justification = models.TextField(blank=True)
    entretien_realise = models.ForeignKey(Entretien, null=True, blank=True, on_delete=models.SET_NULL)
    statut = models.CharField(max_length=10, choices=STATUTS, default="propose", db_index=True)

    class Meta:
        verbose_name = "entretien prévu"
        verbose_name_plural = "planning des entretiens"
        ordering = ["prochaine_date"]

    def __str__(self):
        return f"{self.type_entretien} — {self.vehicule.immatriculation}"


class _Echeance(models.Model):
    """Base commune : statut Valide / Bientôt expirée / Expirée selon la date."""

    class Meta:
        abstract = True

    @property
    def jours_restants(self):
        return (self.date_echeance - timezone.localdate()).days if self.date_echeance else None

    @property
    def etat(self):
        j = self.jours_restants
        if j is None:
            return "inconnu"
        if j < 0:
            return "expiree"
        return "bientot" if j <= max(Parametre.get("alertes_jours_expiration", [30])) else "valide"


class VisiteTechnique(_Echeance, Horodatage):
    RESULTATS = [("favorable", "Favorable"), ("contre_visite", "Contre-visite"), ("defavorable", "Défavorable")]

    vehicule = models.ForeignKey(Vehicule, on_delete=models.PROTECT, related_name="visites")
    date_visite = models.DateField("date de la visite")
    date_prochaine = models.DateField("date de la prochaine visite")
    centre = models.CharField("centre de contrôle", max_length=150, blank=True)
    resultat = models.CharField("résultat", max_length=15, choices=RESULTATS, default="favorable")
    cout = models.DecimalField("coût", **ARGENT)
    observations = models.TextField(blank=True)

    class Meta:
        verbose_name = "visite technique"
        verbose_name_plural = "visites techniques"
        ordering = ["-date_visite"]

    def __str__(self):
        return f"Visite {self.vehicule.immatriculation} — prochaine le {self.date_prochaine:%d/%m/%Y}"

    @property
    def date_echeance(self):
        return self.date_prochaine


class PoliceAssurance(_Echeance, Horodatage):
    vehicule = models.ForeignKey(Vehicule, on_delete=models.PROTECT, related_name="assurances")
    compagnie = models.CharField("compagnie d'assurance", max_length=120)
    numero_police = models.CharField("numéro de police", max_length=60)
    couverture = models.CharField("type de couverture", max_length=120)
    date_souscription = models.DateField(null=True, blank=True)
    date_debut = models.DateField("date de début")
    date_expiration = models.DateField("date d'expiration")
    montant = models.DecimalField(**ARGENT)
    contact_assureur = models.CharField(max_length=200, blank=True)
    renouvelle = models.ForeignKey("self", verbose_name="renouvelle la police", null=True, blank=True, on_delete=models.SET_NULL)
    observations = models.TextField(blank=True)

    class Meta:
        verbose_name = "assurance"
        ordering = ["-date_expiration"]
        constraints = [
            models.UniqueConstraint(fields=["compagnie", "numero_police", "date_debut"], name="police_unique"),
            models.CheckConstraint(condition=Q(date_expiration__gt=models.F("date_debut")), name="assurance_expiration_apres_debut"),
        ]

    def __str__(self):
        return f"{self.compagnie} {self.numero_police} — {self.vehicule.immatriculation}"

    @property
    def date_echeance(self):
        return self.date_expiration


class Incident(Horodatage):
    GRAVITES = [("mineur", "Mineur"), ("moyen", "Moyen"), ("grave", "Grave"), ("critique", "Critique")]
    STATUTS = [("signale", "Signalé"), ("analyse", "En cours d'analyse"), ("traitement", "En cours de traitement"),
               ("resolu", "Résolu"), ("cloture", "Clôturé")]
    RESPONSABILITE = [("non_determinee", "Non déterminée"), ("chauffeur", "Chauffeur responsable"),
                      ("tiers", "Tiers responsable"), ("aucune", "Aucune faute / cause technique")]

    numero = models.CharField("numéro", max_length=30, unique=True, editable=False)
    date = models.DateTimeField(default=timezone.now)
    vehicule = models.ForeignKey(Vehicule, on_delete=models.PROTECT, related_name="incidents")
    chauffeur = models.ForeignKey(Chauffeur, verbose_name="chauffeur effectif", null=True, blank=True,
                                  on_delete=models.PROTECT, related_name="incidents")
    deplacement = models.ForeignKey("deplacements.Deplacement", null=True, blank=True, on_delete=models.SET_NULL)
    lieu = models.CharField(max_length=200, blank=True)
    type_incident = models.CharField("type d'incident", max_length=80)
    description = models.TextField()
    gravite = models.CharField("gravité", max_length=10, choices=GRAVITES, default="mineur")
    temoignages = models.TextField("témoignages", blank=True)
    cout = models.DecimalField("coût éventuel", **ARGENT)
    mesures_prises = models.TextField(blank=True)
    responsable_suivi = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # L'association d'un chauffeur n'est PAS une reconnaissance de responsabilité.
    responsabilite = models.CharField(max_length=15, choices=RESPONSABILITE, default="non_determinee")
    responsabilite_etablie_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                                   on_delete=models.SET_NULL, related_name="+", editable=False)
    statut = models.CharField(max_length=10, choices=STATUTS, default="signale", db_index=True)
    observations = models.TextField(blank=True)

    class Meta:
        verbose_name = "incident"
        ordering = ["-date"]

    def __str__(self):
        return f"{self.numero} — {self.type_incident} ({self.vehicule.immatriculation})"

    def save(self, *args, **kwargs):
        if not self.numero:
            self.numero = SequenceDocument.prochain("incident")
        super().save(*args, **kwargs)


def _chemin_photo(instance, nom):
    return f"entretiens/{instance.entretien_id}/{nom}"


class PhotoEntretien(models.Model):
    """Photo d'un entretien ou d'une réparation, compressée à l'enregistrement."""
    entretien = models.ForeignKey(Entretien, on_delete=models.CASCADE, related_name="photos")
    image = models.ImageField(upload_to=_chemin_photo)
    legende = models.CharField("légende", max_length=150, blank=True)
    taille = models.PositiveIntegerField("taille (octets)", default=0)
    ajoutee_le = models.DateTimeField(auto_now_add=True)
    ajoutee_par = models.ForeignKey("auth.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    exportee_le = models.DateTimeField("exportée le", null=True, blank=True)

    class Meta:
        verbose_name = "photo d'entretien"
        verbose_name_plural = "photos d'entretien"
        ordering = ["ajoutee_le"]

    def __str__(self):
        return f"Photo {self.pk} — {self.entretien}"

    def delete(self, *args, **kwargs):
        stockage, nom = self.image.storage, self.image.name
        super().delete(*args, **kwargs)
        if nom:
            stockage.delete(nom)
