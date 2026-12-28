"""
Cartes carburant, transactions, ravitaillements, demandes de rechargement.

Règle d'or : le solde d'une carte ne se modifie JAMAIS directement.
Solde = solde initial + crédits − débits, uniquement via TransactionCarte
(voir carburant/services.py, opérations atomiques avec verrou).
"""
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q

from core.models import Horodatage, SequenceDocument
from parc.models import Chauffeur, TypeCarburant, Vehicule

ARGENT = dict(max_digits=14, decimal_places=2)
POSITIF = [MinValueValidator(Decimal("0.01"))]


class CarteCarburant(Horodatage):
    STATUTS = [("active", "Active"), ("bloquee", "Bloquée"), ("expiree", "Expirée"), ("archivee", "Archivée")]

    numero = models.CharField("numéro de carte", max_length=40, unique=True)
    fournisseur = models.CharField(max_length=80, blank=True, help_text="Ex. : TOTAL, JOVENA.")
    societe = models.ForeignKey("core.Societe", verbose_name="société", null=True, blank=True, on_delete=models.PROTECT,
                                related_name="cartes_carburant")
    porteur = models.CharField(max_length=120, blank=True,
                               help_text="Pour une carte sans véhicule : PDG, DAJ, véhicule personnel de…")
    vehicule = models.ForeignKey(
        Vehicule, verbose_name="véhicule affecté", null=True, blank=True, on_delete=models.SET_NULL, related_name="cartes"
    )
    date_affectation = models.DateField(null=True, blank=True)
    solde_initial = models.DecimalField(**ARGENT, default=0)
    solde_actuel = models.DecimalField(**ARGENT, default=0, editable=False)
    seuil_minimal = models.DecimalField(**ARGENT, default=0)
    montant_recharge_habituel = models.DecimalField("montant habituel de recharge", **ARGENT, default=0)
    date_expiration = models.DateField(null=True, blank=True)
    statut = models.CharField(max_length=10, choices=STATUTS, default="active", db_index=True)
    observations = models.TextField(blank=True)

    class Meta:
        verbose_name = "carte carburant"
        verbose_name_plural = "cartes carburant"
        ordering = ["numero"]

    def __str__(self):
        return f"Carte {self.numero}"

    def clean(self):
        if self.pk:
            avant = type(self).objects.filter(pk=self.pk).values_list("solde_initial", flat=True).first()
            if avant is not None and Decimal(str(self.solde_initial)) != avant:
                raise ValidationError({"solde_initial": "Le solde d'une carte ne se change pas à la main : faites une "
                                                        "« Demande de rechargement », validée par l'administrateur."})

    def save(self, *args, **kwargs):
        if self._state.adding:
            self.solde_actuel = self.solde_initial
        super().save(*args, **kwargs)

    @property
    def sous_seuil(self):
        return self.solde_actuel <= self.seuil_minimal

    def solde_recalcule(self):
        """Contrôle : recalcule le solde depuis les transactions enregistrées."""
        total = Decimal(self.solde_initial)
        for sens, montant in self.transactions.values_list("sens", "montant"):
            total += sens * montant
        return total


class AffectationCarte(models.Model):
    carte = models.ForeignKey(CarteCarburant, on_delete=models.CASCADE, related_name="historique_affectations")
    vehicule = models.ForeignKey(Vehicule, on_delete=models.PROTECT, related_name="historique_cartes")
    debut = models.DateField("début")
    fin = models.DateField(null=True, blank=True)
    responsable = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        verbose_name = "affectation de carte"
        verbose_name_plural = "historique des affectations de cartes"
        ordering = ["-debut"]
        constraints = [
            models.UniqueConstraint(fields=["carte"], condition=Q(fin__isnull=True), name="carte_une_affectation_ouverte")
        ]

    def __str__(self):
        return f"{self.carte} → {self.vehicule.immatriculation}"


class TransactionCarte(models.Model):
    TYPES = [
        ("recharge", "Recharge"), ("consommation", "Consommation"),
        ("ajustement_credit", "Ajustement créditeur"), ("ajustement_debit", "Ajustement débiteur"),
        ("remboursement", "Remboursement"), ("annulation", "Annulation"),
    ]
    # Sens comptable : +1 crédite la carte, -1 la débite.
    SENS_PAR_TYPE = {"recharge": 1, "consommation": -1, "ajustement_credit": 1, "ajustement_debit": -1, "remboursement": 1}

    reference = models.CharField("référence", max_length=40, unique=True, editable=False)
    carte = models.ForeignKey(CarteCarburant, on_delete=models.PROTECT, related_name="transactions")
    type_operation = models.CharField("type d'opération", max_length=20, choices=TYPES)
    date = models.DateTimeField()
    vehicule = models.ForeignKey(Vehicule, null=True, blank=True, on_delete=models.PROTECT)
    chauffeur = models.ForeignKey(Chauffeur, null=True, blank=True, on_delete=models.PROTECT)
    montant = models.DecimalField(**ARGENT, validators=POSITIF)
    sens = models.SmallIntegerField(choices=[(1, "Crédit"), (-1, "Débit")], editable=False)
    solde_avant = models.DecimalField(**ARGENT, editable=False)
    solde_apres = models.DecimalField(**ARGENT, editable=False)
    transaction_annulee = models.OneToOneField(
        "self", null=True, blank=True, on_delete=models.PROTECT, related_name="annulee_par"
    )
    justificatif = models.FileField(upload_to="carburant/justificatifs/%Y/%m/", blank=True)
    utilisateur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    observations = models.TextField(blank=True)
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "transaction de carte"
        verbose_name_plural = "historique des transactions"
        ordering = ["-date", "-id"]

    def __str__(self):
        signe = "+" if self.sens > 0 else "−"
        return f"{self.reference} {signe}{self.montant:,.0f} Ar".replace(",", " ")

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Une transaction enregistrée ne peut pas être modifiée : passez par une annulation.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Une transaction ne peut pas être supprimée : passez par une annulation.")


class Ravitaillement(Horodatage):
    STATUTS = [("brouillon", "Brouillon"), ("valide", "Validé"), ("annule", "Annulé")]

    numero = models.CharField("numéro", max_length=30, unique=True, editable=False)
    date = models.DateTimeField()
    vehicule = models.ForeignKey(Vehicule, on_delete=models.PROTECT, related_name="ravitaillements")
    chauffeur = models.ForeignKey(Chauffeur, null=True, blank=True, on_delete=models.PROTECT, related_name="ravitaillements")
    carte = models.ForeignKey(CarteCarburant, null=True, blank=True, on_delete=models.PROTECT, related_name="ravitaillements")
    station = models.CharField("station-service", max_length=120, blank=True)
    type_carburant = models.ForeignKey(TypeCarburant, on_delete=models.PROTECT)
    quantite_litres = models.DecimalField("quantité (L)", max_digits=8, decimal_places=2, validators=POSITIF)
    prix_litre = models.DecimalField("prix par litre (Ar)", **ARGENT, validators=POSITIF)
    montant = models.DecimalField("montant total (Ar)", **ARGENT, editable=False)
    kilometrage = models.PositiveIntegerField()
    plein_complet = models.BooleanField("plein complet", default=False)
    deplacement = models.ForeignKey("deplacements.Deplacement", null=True, blank=True, on_delete=models.SET_NULL)
    mode_paiement = models.ForeignKey("finances.ModePaiement", null=True, blank=True, on_delete=models.PROTECT,
                                      help_text="Vide si payé avec la carte carburant.")
    numero_ticket = models.CharField("numéro du ticket", max_length=60, blank=True)
    ticket_exporte_le = models.DateTimeField("photo du ticket exportée le", null=True, blank=True, editable=False)
    nom_personne = models.CharField("nom de la personne qui a fait le plein", max_length=120, blank=True,
                                    help_text="Rempli tout seul avec le chauffeur ; à changer si c'est quelqu'un d'autre.")
    justificatif = models.ImageField("photo du ticket de carburant", upload_to="carburant/tickets/%Y/%m/", blank=True)
    km_parcourus = models.PositiveIntegerField("km depuis le plein précédent", null=True, blank=True, editable=False)
    consommation = models.DecimalField("consommation (L/100 km)", max_digits=6, decimal_places=1, null=True, blank=True,
                                       editable=False)
    cout_km = models.DecimalField("coût carburant par km (Ar)", max_digits=10, decimal_places=0, null=True, blank=True,
                                  editable=False)
    anomalies = models.JSONField(default=list, blank=True, editable=False)
    anomalies_verifiees = models.BooleanField("anomalies vérifiées par un responsable", default=False)
    transaction = models.OneToOneField(TransactionCarte, null=True, blank=True, on_delete=models.PROTECT, editable=False)
    statut = models.CharField(max_length=10, choices=STATUTS, default="brouillon", db_index=True)
    observations = models.TextField(blank=True)

    class Meta:
        verbose_name = "ravitaillement"
        ordering = ["-date"]
        constraints = [
            models.UniqueConstraint(
                fields=["numero_ticket", "station"], condition=~Q(numero_ticket="") & ~Q(statut="annule"),
                name="ticket_unique_par_station",
            )
        ]

    def __str__(self):
        return f"{self.numero} — {self.vehicule.immatriculation} {self.quantite_litres} L"

    def calculer(self):
        """Montant = quantité × prix ; km, consommation et coût par km depuis le plein précédent du véhicule."""
        if self.quantite_litres and self.prix_litre:
            self.quantite_litres, self.prix_litre = Decimal(str(self.quantite_litres)), Decimal(str(self.prix_litre))
            self.montant = (self.quantite_litres * self.prix_litre).quantize(Decimal("1"), ROUND_HALF_UP)
        self.km_parcourus = self.consommation = self.cout_km = None
        if self.vehicule_id and self.date and self.kilometrage is not None:
            prec = (Ravitaillement.objects.filter(vehicule_id=self.vehicule_id, date__lt=self.date)
                    .exclude(statut="annule").exclude(pk=self.pk).order_by("-date").first())
            if prec and self.kilometrage > prec.kilometrage:
                km = self.kilometrage - prec.kilometrage
                self.km_parcourus = km
                self.consommation = (self.quantite_litres / km * 100).quantize(Decimal("0.1"), ROUND_HALF_UP)
                if self.montant:
                    self.cout_km = (self.montant / km).quantize(Decimal("1"), ROUND_HALF_UP)
        return self.montant

    def completer(self):
        """Chauffeur, carte et nom de la personne remplis tout seuls à partir du véhicule s'ils sont vides."""
        if self.vehicule_id:
            v = self.vehicule
            if not self.chauffeur_id and v.chauffeur_principal_id:
                self.chauffeur_id = v.chauffeur_principal_id
            if not self.carte_id:
                carte = CarteCarburant.objects.filter(vehicule_id=v.pk, statut="active").first()
                if carte:
                    self.carte = carte
        if not self.nom_personne and self.chauffeur_id:
            c = self.chauffeur
            self.nom_personne = f"{c.nom} {c.prenom}".strip()

    def avertissements(self):
        alertes = []
        if not self.justificatif:
            alertes.append("Pas de photo du ticket de carburant : ajoutez-la (bouton Modifier) pour garder une preuve.")
        if not self.nom_personne:
            alertes.append("Le nom de la personne qui a fait le plein n'est pas indiqué.")
        if self.vehicule_id and self.kilometrage is not None and self.vehicule.km_actuel and self.kilometrage < self.vehicule.km_actuel:
            alertes.append(f"Kilométrage {self.kilometrage} km inférieur au dernier connu du véhicule "
                           f"({self.vehicule.km_actuel} km) : vérifiez l'odomètre.")
        return alertes

    def save(self, *args, **kwargs):
        if not self.numero:
            self.numero = SequenceDocument.prochain("ravitaillement")
        self.completer()
        self.calculer()
        if self.justificatif and not getattr(self.justificatif, "_committed", True):
            from core.photos import compresser

            try:
                self.justificatif = compresser(self.justificatif.file, self.justificatif.name)
            except ValueError:
                pass  # le formulaire a déjà vérifié que c'est une image
        super().save(*args, **kwargs)


class DemandeRechargement(Horodatage):
    STATUTS = [
        ("brouillon", "Brouillon automatique"), ("en_attente", "En attente"), ("approuvee", "Approuvée"),
        ("effectuee", "Recharge effectuée"), ("refusee", "Refusée"), ("annulee", "Annulée"),
    ]
    STATUTS_OUVERTS = ("brouillon", "en_attente", "approuvee")

    numero = models.CharField("numéro", max_length=30, unique=True, editable=False)
    carte = models.ForeignKey(CarteCarburant, on_delete=models.PROTECT, related_name="demandes_rechargement")
    vehicule = models.ForeignKey(Vehicule, null=True, blank=True, on_delete=models.SET_NULL)
    solde_au_moment = models.DecimalField("solde au moment de la demande", **ARGENT, default=0)
    seuil_minimal = models.DecimalField(**ARGENT, default=0)
    montant_propose = models.DecimalField("montant demandé (Ar)", **ARGENT, default=0,
                                          help_text="Montant à mettre sur la carte. L'administrateur peut le corriger en validant.")
    montant_valide = models.DecimalField("montant validé", **ARGENT, null=True, blank=True)
    calcul_explique = models.TextField("explication du calcul", blank=True)
    motif = models.CharField(max_length=255, blank=True)
    responsable = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    transaction = models.OneToOneField(TransactionCarte, null=True, blank=True, on_delete=models.PROTECT, editable=False)
    statut = models.CharField(max_length=12, choices=STATUTS, default="brouillon", db_index=True)

    class Meta:
        verbose_name = "demande de rechargement"
        verbose_name_plural = "demandes de rechargement"
        ordering = ["-cree_le"]
        permissions = [("approuver_demanderechargement", "Peut approuver et confirmer les recharges de cartes")]
        constraints = [
            # Empêche les demandes en double pour une même carte.
            models.UniqueConstraint(
                fields=["carte"], condition=Q(statut__in=["brouillon", "en_attente", "approuvee"]),
                name="une_demande_ouverte_par_carte",
            )
        ]

    def __str__(self):
        return f"{self.numero} — {self.carte}"

    def clean(self):
        if self._state.adding and self.carte_id and not self.montant_propose and not self.montant_valide:
            raise ValidationError({"montant_propose": "Indiquez le montant à mettre sur la carte."})

    def save(self, *args, **kwargs):
        if not self.numero:
            self.numero = SequenceDocument.prochain("rechargement")
        if self._state.adding and self.carte_id:
            if not self.solde_au_moment:
                self.solde_au_moment = self.carte.solde_actuel
            if not self.seuil_minimal:
                self.seuil_minimal = self.carte.seuil_minimal
            if not self.vehicule_id:
                self.vehicule_id = self.carte.vehicule_id
        super().save(*args, **kwargs)
