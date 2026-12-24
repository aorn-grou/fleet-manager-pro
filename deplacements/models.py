"""Demandes de déplacement, réservations, départs/retours, kilométrage."""
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.utils.timezone import localtime
from django.db.models import Q

from core.models import Departement, Horodatage, SequenceDocument, Societe
from parc.models import Chauffeur, Vehicule

ARGENT = dict(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0"))])


def _proposer_vehicules(v, places=1):
    """Propose jusqu'à 3 véhicules disponibles (même société d'abord) ayant assez de places."""
    from django.db.models import Case, IntegerField, Value, When
    qs = (Vehicule.objects.filter(statut="disponible", nb_places__gte=max(places or 1, 1)).exclude(pk=v.pk)
          .annotate(o=Case(When(societe_id=v.societe_id, then=Value(0)), default=Value(1), output_field=IntegerField()))
          .order_by("o", "immatriculation")[:3])
    noms = ", ".join(f"{x.immatriculation} ({x.marque} {x.modele})" for x in qs)
    return f"Véhicules disponibles : {noms}." if noms else "Aucun autre véhicule disponible pour le moment."


class DemandeDeplacement(Horodatage):
    STATUTS = [
        ("brouillon", "Brouillon"), ("en_attente", "En attente"), ("approuvee", "Approuvée"),
        ("reservee", "Réservée"), ("en_cours", "En déplacement"), ("retour", "Retour enregistré"),
        ("validee", "Validée"), ("facturee", "Facturée"), ("refusee", "Refusée"), ("annulee", "Annulée"),
    ]
    TYPES_COURSE = [("planifiee", "Course planifiée"), ("quotidienne", "Course quotidienne"), ("urgence", "Urgence")]

    numero = models.CharField("numéro", max_length=30, unique=True, editable=False)
    demandeur = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="demandes_deplacement")
    societe = models.ForeignKey(Societe, verbose_name="au nom de la société", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="demandes", help_text="Société qui émettra la facture.")
    societe_facturee = models.ForeignKey(Societe, verbose_name="société facturée", null=True, blank=True, on_delete=models.PROTECT,
                                         related_name="demandes_facturees", help_text="Société qui paiera (peut être une autre société).")
    departement = models.ForeignKey(Departement, verbose_name="service", null=True, blank=True, on_delete=models.SET_NULL)
    client = models.ForeignKey("finances.Client", verbose_name="client externe", null=True, blank=True, on_delete=models.SET_NULL,
                               help_text="Seulement si la facture va à un client hors des sociétés.")
    type_course = models.CharField("type de course", max_length=12, choices=TYPES_COURSE, default="planifiee", db_index=True)
    depart_prevu = models.DateTimeField("départ prévu")
    retour_prevu = models.DateTimeField("retour prévu")
    lieu_depart = models.CharField("lieu de départ", max_length=200)
    destination = models.CharField(max_length=200)
    etapes = models.TextField("étapes intermédiaires", blank=True, help_text="Une étape par ligne.")
    motif = models.TextField()
    nb_passagers = models.PositiveSmallIntegerField("nombre de passagers", default=1)
    vehicule_demande = models.ForeignKey(Vehicule, verbose_name="véhicule", null=True, blank=True, on_delete=models.SET_NULL)
    chauffeur = models.ForeignKey(Chauffeur, null=True, blank=True, on_delete=models.SET_NULL)
    distance_estimee = models.DecimalField("distance estimée (km)", max_digits=8, decimal_places=1, null=True, blank=True)
    duree_estimee_min = models.PositiveIntegerField("durée estimée (min)", null=True, blank=True)
    distance_source = models.CharField(
        max_length=12, choices=[("carte", "Service cartographique"), ("manuelle", "Saisie manuelle")], blank=True
    )
    tarif_km = models.DecimalField("tarif kilométrique (Ar)", max_digits=14, decimal_places=2, null=True, blank=True)
    cout_estime = models.DecimalField("coût estimé (Ar)", max_digits=14, decimal_places=2, null=True, blank=True)
    statut = models.CharField(max_length=12, choices=STATUTS, default="brouillon", db_index=True)
    motif_refus = models.TextField(blank=True)
    observations = models.TextField(blank=True)

    class Meta:
        verbose_name = "demande de déplacement"
        verbose_name_plural = "demandes de déplacement"
        ordering = ["-depart_prevu"]
        permissions = [("approuver_demandedeplacement", "Peut approuver ou refuser les demandes de déplacement")]
        constraints = [models.CheckConstraint(condition=Q(retour_prevu__gt=models.F("depart_prevu")), name="demande_retour_apres_depart")]

    def __str__(self):
        return f"{self.numero} — {self.trajet}"

    def avertissements(self):
        """Points à signaler sans bloquer l'enregistrement."""
        alertes = []
        v = self.vehicule_demande if self.vehicule_demande_id else None
        if v and self.nb_passagers > v.nb_places:
            alertes.append(f"Attention : {self.nb_passagers} passagers pour {v.nb_places} places dans le {v.immatriculation}. "
                           "La demande est enregistrée ; vérifiez si un véhicule plus grand ou un 2ᵉ véhicule est nécessaire.")
        return alertes

    @property
    def trajet(self):
        """Départ → étapes → destination (ex. IMM Anosy → Ivandry → IMM Anosy)."""
        etapes = [e.strip() for e in (self.etapes or "").splitlines() if e.strip()]
        return " → ".join([self.lieu_depart, *etapes, self.destination])

    def clean(self):
        v = self.vehicule_demande if self.vehicule_demande_id else None
        if self.statut in ("brouillon", "en_attente", "approuvee"):
            if v and not v.utilisable:
                raise ValidationError({"vehicule_demande": f"Le véhicule {v.immatriculation} est « {v.get_statut_display()} » : "
                                       f"il ne peut pas être réservé. {_proposer_vehicules(v, self.nb_passagers)}"})
            c = self.chauffeur if self.chauffeur_id else None
            if c and c.statut in ("conge", "absent", "suspendu", "archive"):
                raise ValidationError({"chauffeur": f"{c} est « {c.get_statut_display()} » : choisissez un autre chauffeur."})
            if c and v:
                ok, raison = c.peut_conduire(v)
                if not ok:
                    raise ValidationError({"chauffeur": f"{c} ne peut pas conduire ce véhicule : {raison}"})

    def calculer_cout_estime(self):
        if self.distance_estimee is not None and self.tarif_km is not None:
            self.cout_estime = (Decimal(self.distance_estimee) * self.tarif_km).quantize(Decimal("1"), ROUND_HALF_UP)
        return self.cout_estime

    def save(self, *args, **kwargs):
        if not self.numero:
            self.numero = SequenceDocument.prochain("demande")
        if self.tarif_km is None and self.vehicule_demande_id:
            self.tarif_km = self.vehicule_demande.tarif_applicable
        self.calculer_cout_estime()
        super().save(*args, **kwargs)


class Passager(models.Model):
    demande = models.ForeignKey(DemandeDeplacement, on_delete=models.CASCADE, related_name="passagers")
    nom = models.CharField(max_length=150)
    fonction = models.CharField(max_length=120, blank=True)

    class Meta:
        verbose_name = "passager"

    def __str__(self):
        return self.nom


class Reservation(Horodatage):
    STATUTS = [("active", "Active"), ("terminee", "Terminée"), ("annulee", "Annulée")]

    demande = models.ForeignKey(DemandeDeplacement, null=True, blank=True, on_delete=models.CASCADE, related_name="reservations")
    vehicule = models.ForeignKey(Vehicule, on_delete=models.PROTECT, related_name="reservations")
    chauffeur = models.ForeignKey(Chauffeur, null=True, blank=True, on_delete=models.PROTECT, related_name="reservations")
    debut = models.DateTimeField("début")
    fin = models.DateTimeField()
    statut = models.CharField(max_length=10, choices=STATUTS, default="active", db_index=True)
    observations = models.TextField(blank=True)

    class Meta:
        verbose_name = "réservation"
        ordering = ["debut"]
        constraints = [models.CheckConstraint(condition=Q(fin__gt=models.F("debut")), name="reservation_fin_apres_debut")]

    def __str__(self):
        return f"{self.vehicule.immatriculation} {localtime(self.debut):%d/%m/%Y %H:%M}"

    def conflits(self):
        """Doubles réservations : même véhicule ou même chauffeur, périodes qui se chevauchent."""
        cible = Q(vehicule_id=self.vehicule_id)
        if self.chauffeur_id:
            cible |= Q(chauffeur_id=self.chauffeur_id)
        return Reservation.objects.filter(cible, statut="active", debut__lt=self.fin, fin__gt=self.debut).exclude(pk=self.pk)

    def clean(self):
        if self._state.adding and self.statut == "active" and self.vehicule_id and not self.vehicule.utilisable:
            v = self.vehicule
            raise ValidationError(f"Le véhicule {v.immatriculation} est « {v.get_statut_display()} » : réservation impossible. "
                                  f"{_proposer_vehicules(v)}")
        if self.debut and self.fin and self.statut == "active" and self.conflits().exists():
            c = self.conflits().first()
            raise ValidationError(f"Double réservation : conflit avec {c} (jusqu'au {localtime(c.fin):%d/%m/%Y %H:%M}).")

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        v = self.vehicule
        if self.statut == "active" and v.statut == "disponible":
            v.statut = "reserve"
            v.save(update_fields=["statut", "modifie_le"])
        elif self.statut != "active" and v.statut == "reserve" and not v.reservations.filter(statut="active").exists():
            v.statut = "disponible"
            v.save(update_fields=["statut", "modifie_le"])


class Deplacement(Horodatage):
    STATUTS = [("en_cours", "En cours"), ("retour", "Retour enregistré"), ("valide", "Validé"), ("annule", "Annulé")]

    demande = models.OneToOneField(DemandeDeplacement, null=True, blank=True, on_delete=models.PROTECT, related_name="deplacement")
    vehicule = models.ForeignKey(Vehicule, on_delete=models.PROTECT, related_name="deplacements")
    chauffeur = models.ForeignKey(Chauffeur, verbose_name="chauffeur effectif", on_delete=models.PROTECT, related_name="deplacements")
    # Départ
    depart_reel = models.DateTimeField("départ réel")
    km_depart = models.PositiveIntegerField("kilométrage de départ")
    carburant_depart = models.CharField("niveau de carburant au départ", max_length=20, blank=True)
    etat_depart = models.TextField("état au départ", blank=True)
    # Retour
    retour_reel = models.DateTimeField("retour réel", null=True, blank=True)
    km_retour = models.PositiveIntegerField("kilométrage de retour", null=True, blank=True)
    carburant_retour = models.CharField("niveau de carburant au retour", max_length=20, blank=True)
    etat_retour = models.TextField("état au retour", blank=True)
    incidents = models.TextField(blank=True)
    frais_supplementaires = models.DecimalField(**ARGENT, default=0)
    # Valeur historique du tarif utilisé (conservée même si le tarif change ensuite)
    tarif_km_applique = models.DecimalField("tarif kilométrique appliqué", max_digits=14, decimal_places=2, blank=True)
    distance_reelle = models.PositiveIntegerField("distance réelle (km)", null=True, blank=True, editable=False)
    cout = models.DecimalField("coût du déplacement (Ar)", max_digits=14, decimal_places=2, null=True, blank=True, editable=False)
    statut = models.CharField(max_length=10, choices=STATUTS, default="en_cours", db_index=True)
    observations = models.TextField(blank=True)

    class Meta:
        verbose_name = "déplacement"
        ordering = ["-depart_reel"]
        constraints = [
            models.CheckConstraint(
                condition=Q(km_retour__isnull=True) | Q(km_retour__gte=models.F("km_depart")),
                name="km_retour_superieur_depart",
            )
        ]

    def __str__(self):
        return f"{self.vehicule.immatriculation} — {localtime(self.depart_reel):%d/%m/%Y}"

    def clean(self):
        if self._state.adding and self.demande_id and self.demande.statut not in ("approuvee", "reservee"):
            raise ValidationError({"demande": f"La demande {self.demande.numero} est « {self.demande.get_statut_display()} » : "
                                              "seule une demande approuvée ou réservée peut partir."})
        if self._state.adding and self.vehicule_id and not self.vehicule.utilisable and self.vehicule.statut != "reserve":
            raise ValidationError({"vehicule": f"Le véhicule {self.vehicule.immatriculation} est « {self.vehicule.get_statut_display()} » : "
                                               "il ne peut pas partir."})
        if self.km_retour is not None and self.km_retour < self.km_depart:
            raise ValidationError({"km_retour": "Le kilométrage de retour est inférieur au kilométrage de départ : vérifiez la saisie."})
        if self.retour_reel and self.retour_reel <= self.depart_reel:
            raise ValidationError({"retour_reel": "Le retour doit être postérieur au départ."})

    def calculer(self):
        """Distance réelle = km retour − km départ ; Coût = distance × tarif."""
        if self.km_retour is not None:
            self.distance_reelle = self.km_retour - self.km_depart
            self.cout = (Decimal(self.distance_reelle) * self.tarif_km_applique).quantize(Decimal("1"), ROUND_HALF_UP)
        return self.distance_reelle, self.cout

    def save(self, *args, **kwargs):
        if self.tarif_km_applique is None or (not self.tarif_km_applique and self.demande_id and self.demande.tarif_km):
            # Le tarif écrit dans la demande passe avant le tarif du véhicule (il peut être négocié pour cette course)
            if self.demande_id and self.demande.tarif_km:
                self.tarif_km_applique = self.demande.tarif_km
            else:
                self.tarif_km_applique = self.vehicule.tarif_applicable or 0
        self.calculer()
        if self.km_retour is not None and self.statut == "en_cours":
            self.statut = "retour"
        super().save(*args, **kwargs)
        self.mettre_a_jour_modules()

    def mettre_a_jour_modules(self):
        """Statuts du véhicule, du chauffeur et de la demande selon l'avancement du déplacement."""
        v, c, d = self.vehicule, self.chauffeur, self.demande
        if self.statut == "en_cours":
            if v.statut in ("disponible", "reserve"):
                v.statut = "en_deplacement"
                v.save(update_fields=["statut", "modifie_le"])
            if c.statut in ("disponible", "affecte"):
                c.statut = "en_deplacement"
                c.save(update_fields=["statut", "modifie_le"])
            if d and d.statut in ("approuvee", "reservee"):
                d.statut = "en_cours"
                d.save(update_fields=["statut", "modifie_le"])
                d.reservations.filter(statut="active").update(statut="terminee")
        elif self.statut in ("retour", "valide"):
            champs = []
            if v.statut == "en_deplacement":
                v.statut = "disponible"
                champs.append("statut")
            if self.km_retour and self.km_retour > v.km_actuel:
                v.km_actuel = self.km_retour
                champs.append("km_actuel")
                ReleveKilometrage.objects.get_or_create(vehicule=v, source="deplacement", reference=f"DEP-{self.pk}",
                                                        defaults={"date": self.retour_reel or self.depart_reel, "kilometrage": self.km_retour})
            if champs:
                v.save(update_fields=champs + ["modifie_le"])
            if c.statut == "en_deplacement":
                c.statut = "disponible"
                c.save(update_fields=["statut", "modifie_le"])
            if d and d.statut in ("en_cours", "approuvee", "reservee"):
                d.statut = "retour"
                d.save(update_fields=["statut", "modifie_le"])


class ReleveKilometrage(models.Model):
    SOURCES = [("deplacement", "Déplacement"), ("ravitaillement", "Ravitaillement"), ("affectation", "Affectation"),
               ("entretien", "Entretien"), ("manuel", "Saisie manuelle"), ("gps", "Capture GPS")]

    vehicule = models.ForeignKey(Vehicule, on_delete=models.CASCADE, related_name="releves_km")
    date = models.DateTimeField()
    kilometrage = models.PositiveIntegerField()
    source = models.CharField(max_length=15, choices=SOURCES)
    reference = models.CharField(max_length=60, blank=True)
    incoherent = models.BooleanField("incohérence signalée", default=False)
    saisi_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "relevé de kilométrage"
        verbose_name_plural = "relevés de kilométrage"
        ordering = ["-date"]

    def __str__(self):
        return f"{self.vehicule.immatriculation} : {self.kilometrage} km"
