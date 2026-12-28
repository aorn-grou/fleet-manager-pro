"""Gestion du parc : véhicules, chauffeurs, affectations, disponibilités."""
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

from core.models import Departement, Horodatage, Societe

ARGENT = dict(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0"))])


class CategoriePermis(models.Model):
    code = models.CharField(max_length=10, unique=True)  # A, B, C, D, E…
    libelle = models.CharField(max_length=120, blank=True)

    class Meta:
        verbose_name = "catégorie de permis"
        verbose_name_plural = "catégories de permis"
        ordering = ["code"]

    def __str__(self):
        return self.code


class TypeCarburant(models.Model):
    nom = models.CharField(max_length=40, unique=True)  # Gasoil, Essence…

    class Meta:
        verbose_name = "type de carburant"
        verbose_name_plural = "types de carburant"
        ordering = ["nom"]

    def __str__(self):
        return self.nom


class CategorieVehicule(models.Model):
    nom = models.CharField(max_length=80, unique=True)  # Berline, 4x4, Camion…
    tarif_km = models.DecimalField("tarif kilométrique (Ar)", **ARGENT, default=0)
    permis_requis = models.ForeignKey(CategoriePermis, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        verbose_name = "catégorie de véhicule"
        verbose_name_plural = "catégories de véhicule"
        ordering = ["nom"]

    def __str__(self):
        return self.nom


class Vehicule(Horodatage):
    STATUTS = [
        ("disponible", "Disponible"), ("reserve", "Réservé"), ("en_deplacement", "En déplacement"),
        ("en_reparation", "En réparation"), ("immobilise", "Hors service (HS)"), ("archive", "Archivé"),
    ]
    ETATS = [("bon", "Bon"), ("moyen", "Moyen"), ("mauvais", "Mauvais")]

    code = models.CharField("identifiant", max_length=20, unique=True, blank=True,
                            help_text="Laissé vide : créé automatiquement à partir de l'immatriculation.")
    photo = models.ImageField(upload_to="vehicules/", blank=True)
    marque = models.CharField(max_length=60)
    modele = models.CharField("modèle", max_length=60)
    categorie = models.ForeignKey(CategorieVehicule, verbose_name="type de véhicule", on_delete=models.PROTECT)
    immatriculation = models.CharField(max_length=20, unique=True)
    numero_vignette = models.CharField("numéro de vignette", max_length=40, blank=True,
                                       help_text="Facultatif : numéro inscrit sur la vignette de l'automobile.")
    numero_chassis = models.CharField("numéro de châssis", max_length=40, unique=True, null=True, blank=True)
    numero_serie = models.CharField("numéro de série", max_length=40, blank=True)
    annee_circulation = models.PositiveSmallIntegerField("année de mise en circulation", null=True, blank=True)
    date_acquisition = models.DateField(null=True, blank=True)
    type_carburant = models.ForeignKey(TypeCarburant, on_delete=models.PROTECT)
    capacite_reservoir = models.DecimalField("capacité du réservoir (L)", max_digits=6, decimal_places=1)
    nb_places = models.PositiveSmallIntegerField("nombre de places", default=5)
    km_initial = models.PositiveIntegerField("kilométrage initial", default=0)
    km_actuel = models.PositiveIntegerField("kilométrage actuel", default=0)
    conso_moyenne = models.DecimalField("consommation moyenne réelle (L/100 km)", max_digits=6, decimal_places=1,
                                        null=True, blank=True, editable=False)
    cout_km_carburant = models.DecimalField("coût carburant moyen par km (Ar)", max_digits=10, decimal_places=0,
                                            null=True, blank=True, editable=False)
    conso_theorique = models.DecimalField(
        "consommation théorique (L/100 km)", max_digits=5, decimal_places=2, null=True, blank=True
    )
    tarif_km = models.DecimalField(
        "tarif kilométrique propre (Ar)", max_digits=14, decimal_places=2, null=True, blank=True,
        help_text="Laisser vide pour utiliser le tarif de la catégorie.",
    )
    chauffeur_principal = models.ForeignKey(
        "Chauffeur", null=True, blank=True, on_delete=models.SET_NULL, related_name="vehicules_principaux"
    )
    chauffeur_remplacant = models.ForeignKey(
        "Chauffeur", verbose_name="chauffeur remplaçant", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="vehicules_remplacant",
    )
    societe = models.ForeignKey(Societe, verbose_name="société propriétaire", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="vehicules")
    departement = models.ForeignKey(Departement, verbose_name="service", null=True, blank=True, on_delete=models.SET_NULL)
    etat_general = models.CharField("état général", max_length=10, choices=ETATS, default="bon")
    statut = models.CharField(max_length=15, choices=STATUTS, default="disponible", db_index=True)
    observations = models.TextField(blank=True)

    class Meta:
        verbose_name = "véhicule"
        ordering = ["immatriculation"]

    def recalculer_conso(self, derniers=10):
        """Moyennes réelles sur les derniers pleins validés : litres et coûts divisés par les km parcourus."""
        from decimal import ROUND_HALF_UP, Decimal

        pleins = list(self.ravitaillements.filter(statut="valide").order_by("-date")[:derniers])[::-1]
        self.conso_moyenne = self.cout_km_carburant = None
        if len(pleins) >= 2 and pleins[-1].kilometrage > pleins[0].kilometrage:
            km = pleins[-1].kilometrage - pleins[0].kilometrage
            litres = sum(p.quantite_litres for p in pleins[1:])
            argent = sum(p.montant or 0 for p in pleins[1:])
            self.conso_moyenne = (litres / km * 100).quantize(Decimal("0.1"), ROUND_HALF_UP)
            self.cout_km_carburant = (Decimal(argent) / km).quantize(Decimal("1"), ROUND_HALF_UP)
        self.save(update_fields=["conso_moyenne", "cout_km_carburant", "modifie_le"])

    def __str__(self):
        return f"{self.immatriculation} — {self.marque} {self.modele}"

    def clean(self):
        if self._state.adding and (self.km_actuel or 0) < (self.km_initial or 0):
            self.km_actuel = self.km_initial  # à la création, le compteur part du kilométrage initial
        if self.km_actuel < self.km_initial:
            raise ValidationError({"km_actuel": "Le kilométrage actuel ne peut pas être inférieur au kilométrage initial."})
        if self.chauffeur_principal_id and self.chauffeur_principal_id == self.chauffeur_remplacant_id:
            raise ValidationError({"chauffeur_remplacant": "Le remplaçant doit être différent du chauffeur principal."})

    def save(self, *args, **kwargs):
        if self._state.adding and not self.km_actuel:
            self.km_actuel = self.km_initial
        if not self.code:
            base = "".join(ch for ch in (self.immatriculation or "VEH").upper() if ch.isalnum())[:16] or "VEH"
            code, n = base, 1
            while Vehicule.objects.filter(code=code).exclude(pk=self.pk).exists():
                n += 1
                code = f"{base[:16]}-{n}"
            self.code = code
        super().save(*args, **kwargs)

    @property
    def tarif_applicable(self):
        return self.tarif_km if self.tarif_km is not None else self.categorie.tarif_km

    @property
    def utilisable(self):
        return self.statut in ("disponible", "reserve")


class Chauffeur(Horodatage):
    STATUTS = [
        ("disponible", "Disponible"), ("affecte", "Affecté"), ("en_deplacement", "En déplacement"),
        ("conge", "En congé"), ("absent", "Absent"), ("suspendu", "Suspendu"), ("archive", "Archivé"),
    ]

    matricule = models.CharField(max_length=20, unique=True, blank=True,
                                 help_text="Laissé vide : numéro attribué automatiquement (CH-0001…).")
    nom = models.CharField(max_length=80)
    prenom = models.CharField("prénom", max_length=80, blank=True)
    photo = models.ImageField(upload_to="chauffeurs/", blank=True)
    date_naissance = models.DateField(null=True, blank=True)
    telephone = models.CharField("téléphone", max_length=40, blank=True)
    fonction = models.CharField(max_length=120, blank=True, help_text="Ex. : AMBULANCIER garde 24h, COURSIER, CHAUFFEUR CAMION, DIRECTION.")
    adresse = models.TextField(blank=True)
    date_recrutement = models.DateField(null=True, blank=True)
    numero_permis = models.CharField("numéro du permis", max_length=40, unique=True, null=True, blank=True,
                                     help_text="À compléter dès que possible.")
    categories_permis = models.ManyToManyField(CategoriePermis, verbose_name="catégories du permis", blank=True)
    date_delivrance_permis = models.DateField("date de délivrance", null=True, blank=True)
    date_expiration_permis = models.DateField("date d'expiration du permis", null=True, blank=True)
    annees_experience = models.PositiveSmallIntegerField("années d'expérience", default=0)
    societe = models.ForeignKey(Societe, verbose_name="société employeur", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="chauffeurs")
    departement = models.ForeignKey(Departement, verbose_name="service", null=True, blank=True, on_delete=models.SET_NULL)
    utilisateur = models.OneToOneField(
        settings.AUTH_USER_MODEL, verbose_name="compte utilisateur", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="chauffeur",
    )
    statut = models.CharField(max_length=15, choices=STATUTS, default="disponible", db_index=True)
    observations = models.TextField(blank=True)

    class Meta:
        verbose_name = "chauffeur"
        ordering = ["nom", "prenom"]

    def __str__(self):
        return f"{self.nom} {self.prenom}".strip() + f" ({self.matricule})"

    def save(self, *args, **kwargs):
        if not self.numero_permis:
            self.numero_permis = None  # plusieurs chauffeurs peuvent être « à compléter »
        if not self.matricule:
            n = Chauffeur.objects.count() + 1
            while Chauffeur.objects.filter(matricule=f"CH-{n:04d}").exists():
                n += 1
            self.matricule = f"CH-{n:04d}"
        super().save(*args, **kwargs)

    @property
    def permis_valide(self):
        return self.date_expiration_permis is None or self.date_expiration_permis >= timezone.localdate()

    def peut_conduire(self, vehicule):
        """Retourne (oui/non, raison) — compatibilité permis / véhicule."""
        if not self.permis_valide:
            return False, "Permis expiré."
        requis = vehicule.categorie.permis_requis
        if requis and not self.categories_permis.filter(pk=requis.pk).exists():
            return False, f"Le permis {requis.code} est requis."
        return True, ""

    @property
    def vehicule_actuel(self):
        aff = self.affectations.filter(statut="active").select_related("vehicule").order_by("-debut").first()
        return aff.vehicule if aff else None


class AffectationChauffeur(Horodatage):
    TYPES = [
        ("permanente", "Affectation permanente"), ("temporaire", "Affectation temporaire"),
        ("deplacement", "Pour un déplacement"), ("remplacement", "En remplacement"),
    ]
    STATUTS = [("brouillon", "Brouillon"), ("active", "Active"), ("terminee", "Terminée"), ("annulee", "Annulée")]
    # Types qui occupent réellement le véhicule et le chauffeur sur la période.
    TYPES_OPERATIONNELS = ("temporaire", "deplacement", "remplacement")

    numero = models.CharField("numéro", max_length=30, unique=True, editable=False)
    chauffeur = models.ForeignKey(Chauffeur, on_delete=models.PROTECT, related_name="affectations")
    vehicule = models.ForeignKey(Vehicule, verbose_name="véhicule", on_delete=models.PROTECT, related_name="affectations")
    type_affectation = models.CharField("type", max_length=15, choices=TYPES)
    debut = models.DateTimeField("début")
    fin = models.DateTimeField(null=True, blank=True)
    km_prise = models.PositiveIntegerField("kilométrage de prise en charge", null=True, blank=True)
    km_restitution = models.PositiveIntegerField("kilométrage de restitution", null=True, blank=True)
    etat_depart = models.TextField("état du véhicule au départ", blank=True)
    etat_restitution = models.TextField("état à la restitution", blank=True)
    motif = models.CharField(max_length=255, blank=True)
    remplace = models.ForeignKey(
        "self", verbose_name="remplace l'affectation", null=True, blank=True, on_delete=models.SET_NULL
    )
    deplacement = models.ForeignKey(
        "deplacements.Deplacement", null=True, blank=True, on_delete=models.SET_NULL, related_name="affectations"
    )
    responsable = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    statut = models.CharField(max_length=10, choices=STATUTS, default="brouillon", db_index=True)
    observations = models.TextField(blank=True)

    class Meta:
        verbose_name = "affectation"
        ordering = ["-debut"]
        constraints = [
            models.UniqueConstraint(
                fields=["vehicule"], condition=Q(statut="active", type_affectation="permanente"),
                name="une_affectation_permanente_active_par_vehicule",
            ),
            models.UniqueConstraint(
                fields=["chauffeur"], condition=Q(statut="active", type_affectation="permanente"),
                name="une_affectation_permanente_active_par_chauffeur",
            ),
            models.CheckConstraint(condition=Q(fin__isnull=True) | Q(fin__gt=models.F("debut")), name="affectation_fin_apres_debut"),
        ]

    def __str__(self):
        return f"{self.numero} — {self.chauffeur} / {self.vehicule.immatriculation}"

    def conflits(self):
        """Affectations opérationnelles qui se chevauchent sur la même période."""
        if self.type_affectation not in self.TYPES_OPERATIONNELS:
            return AffectationChauffeur.objects.none()
        fin = self.fin
        qs = AffectationChauffeur.objects.filter(
            statut="active", type_affectation__in=self.TYPES_OPERATIONNELS,
        ).filter(Q(vehicule_id=self.vehicule_id) | Q(chauffeur_id=self.chauffeur_id)).exclude(pk=self.pk)
        qs = qs.filter(Q(fin__isnull=True) | Q(fin__gt=self.debut))
        if fin:
            qs = qs.filter(debut__lt=fin)
        return qs

    def clean(self):
        if self.chauffeur_id and self.vehicule_id:
            ok, raison = self.chauffeur.peut_conduire(self.vehicule)
            if not ok:
                raise ValidationError(f"Chauffeur incompatible avec ce véhicule : {raison}")
        if self.statut in ("brouillon", "active") and self.debut and self.conflits().exists():
            c = self.conflits().first()
            raise ValidationError(f"Conflit avec l'affectation {c.numero} sur la même période.")
        if self.km_prise is not None and self.km_restitution is not None and self.km_restitution < self.km_prise:
            raise ValidationError({"km_restitution": "Le kilométrage de restitution est inférieur à celui de prise en charge."})

    def save(self, *args, **kwargs):
        if not self.numero:
            from core.models import SequenceDocument
            self.numero = SequenceDocument.prochain("affectation")
        super().save(*args, **kwargs)


class DisponibiliteChauffeur(Horodatage):
    TYPES = [("maladie", "Maladie"), ("conge", "Congé"), ("absence", "Absence"), ("suspension", "Suspension"), ("formation", "Formation")]

    chauffeur = models.ForeignKey(Chauffeur, on_delete=models.CASCADE, related_name="indisponibilites")
    type_indisponibilite = models.CharField("type", max_length=12, choices=TYPES)
    debut = models.DateTimeField("début")
    fin = models.DateTimeField()
    motif = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = "indisponibilité de chauffeur"
        verbose_name_plural = "indisponibilités des chauffeurs"
        ordering = ["-debut"]
        constraints = [models.CheckConstraint(condition=Q(fin__gt=models.F("debut")), name="indispo_fin_apres_debut")]

    def __str__(self):
        return f"{self.chauffeur} — {self.get_type_indisponibilite_display()}"


class PlanningChauffeur(models.Model):
    """Une journée d'un chauffeur : travail (avec son véhicule), repos, maladie, congé… et qui le remplace."""
    STATUTS = [("travail", "Travail"), ("repos", "Repos"), ("maladie", "Malade"), ("conge", "Congé"),
               ("absence", "Absent"), ("formation", "Formation"), ("suspension", "Suspendu")]
    ABSENCES = ("maladie", "conge", "absence", "formation", "suspension")

    date = models.DateField(db_index=True)
    chauffeur = models.ForeignKey(Chauffeur, on_delete=models.CASCADE, related_name="planning")
    statut = models.CharField(max_length=12, choices=STATUTS, default="travail")
    vehicule = models.ForeignKey(Vehicule, verbose_name="véhicule conduit", null=True, blank=True,
                                 on_delete=models.SET_NULL, related_name="planning")
    remplace = models.ForeignKey(Chauffeur, verbose_name="remplace", null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="remplacements")
    genere = models.BooleanField("créé par le générateur", default=True)
    observations = models.CharField(max_length=255, blank=True)

    class Meta:
        verbose_name = "journée de planning"
        verbose_name_plural = "planning des chauffeurs"
        ordering = ["date", "chauffeur__nom"]
        constraints = [models.UniqueConstraint(fields=["date", "chauffeur"], name="planning_un_par_jour")]

    def __str__(self):
        return f"{self.date:%d/%m/%Y} — {self.chauffeur} : {self.get_statut_display()}"
