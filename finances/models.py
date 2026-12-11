"""
Facturation, paiements, dépenses.

- Une facture naît en BROUILLON, sans numéro définitif.
- Le numéro définitif (FAC-AAAA-NNNNN) est attribué à la validation, sans doublon.
- Une facture validée ne se modifie plus : correction par avoir ou annulation.
- Les recharges de cartes carburant sont des mouvements de trésorerie, PAS
  des dépenses d'exploitation : seule la consommation compte (pas de double comptage).
"""
from decimal import Decimal, ROUND_HALF_UP

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.db.models import Q, Sum
from django.utils import timezone

from core.models import Departement, Horodatage, JournalActivite, SequenceDocument, Societe
from parc.models import Chauffeur, Vehicule

ARGENT = dict(max_digits=14, decimal_places=2)
ZERO = Decimal("0")


def arrondi(x):
    return Decimal(x).quantize(Decimal("1"), ROUND_HALF_UP)


class ModePaiement(models.Model):
    nom = models.CharField(max_length=60, unique=True)  # Espèces, Virement, Chèque, Mobile Money…
    actif = models.BooleanField(default=True)

    class Meta:
        verbose_name = "mode de paiement"
        verbose_name_plural = "modes de paiement"
        ordering = ["nom"]

    def __str__(self):
        return self.nom


class Taxe(models.Model):
    nom = models.CharField(max_length=60, unique=True)  # ex. TVA
    taux = models.DecimalField("taux (%)", max_digits=5, decimal_places=2,
                               validators=[MinValueValidator(0), MaxValueValidator(100)])
    active = models.BooleanField(default=True)

    class Meta:
        verbose_name = "taxe"

    def __str__(self):
        return f"{self.nom} {self.taux} %"


class Client(Horodatage):
    nom = models.CharField(max_length=150)
    departement = models.ForeignKey(Departement, verbose_name="service interne", null=True, blank=True, on_delete=models.SET_NULL)
    contact = models.CharField(max_length=120, blank=True)
    telephone = models.CharField(max_length=40, blank=True)
    email = models.EmailField(blank=True)
    adresse = models.TextField(blank=True)
    nif = models.CharField("NIF", max_length=40, blank=True)
    stat = models.CharField("STAT", max_length=40, blank=True)
    actif = models.BooleanField(default=True)

    class Meta:
        verbose_name = "client"
        ordering = ["nom"]

    def __str__(self):
        return self.nom


class Facture(Horodatage):
    STATUTS = [("brouillon", "Brouillon"), ("non_payee", "Validée — non payée"),
               ("partielle", "Partiellement payée"), ("payee", "Payée"), ("annulee", "Annulée")]

    numero = models.CharField("numéro définitif", max_length=30, unique=True, null=True, blank=True, editable=False)
    date = models.DateField(default=timezone.localdate)
    echeance = models.DateField("date d'échéance", null=True, blank=True)
    societe_emettrice = models.ForeignKey(Societe, verbose_name="société émettrice", null=True, blank=True, on_delete=models.PROTECT,
                                          related_name="factures_emises", help_text="Son logo et ses coordonnées figurent sur la facture.")
    societe_cliente = models.ForeignKey(Societe, verbose_name="société facturée", null=True, blank=True, on_delete=models.PROTECT,
                                        related_name="factures_recues")
    client = models.ForeignKey(Client, verbose_name="client externe", null=True, blank=True, on_delete=models.PROTECT,
                               related_name="factures", help_text="À remplir seulement si la facture ne va pas à une société du groupe.")
    demande = models.ForeignKey("deplacements.DemandeDeplacement", null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="factures", editable=False)
    departement = models.ForeignKey(Departement, verbose_name="service", null=True, blank=True, on_delete=models.SET_NULL)
    remise = models.DecimalField("remise (Ar)", **ARGENT, default=0, validators=[MinValueValidator(0)])
    taxe = models.ForeignKey(Taxe, null=True, blank=True, on_delete=models.PROTECT)
    taux_taxe = models.DecimalField("taux de taxe appliqué (%)", max_digits=5, decimal_places=2, default=0, editable=False)
    montant_ht = models.DecimalField("montant hors taxe", **ARGENT, default=0, editable=False)
    montant_taxe = models.DecimalField(**ARGENT, default=0, editable=False)
    total = models.DecimalField("montant total", **ARGENT, default=0, editable=False)
    montant_paye = models.DecimalField("montant payé", **ARGENT, default=0, editable=False)
    est_avoir = models.BooleanField("avoir", default=False, editable=False)
    facture_origine = models.ForeignKey("self", null=True, blank=True, on_delete=models.PROTECT, related_name="avoirs", editable=False)
    statut = models.CharField(max_length=10, choices=STATUTS, default="brouillon", db_index=True)
    motif_annulation = models.TextField(blank=True, editable=False)
    observations = models.TextField(blank=True)
    valide_par = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+", editable=False)
    valide_le = models.DateTimeField(null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "facture"
        ordering = ["-date", "-id"]
        permissions = [("valider_facture", "Peut valider une facture"), ("annuler_facture", "Peut annuler une facture")]

    def __str__(self):
        return self.numero or f"Brouillon n°{self.pk or '—'}"

    @property
    def destinataire(self):
        return self.societe_cliente or self.client

    def clean(self):
        if not self.societe_cliente_id and not self.client_id:
            raise ValidationError("Choisissez la société facturée (ou, à défaut, un client externe).")
        if self.societe_cliente_id and self.client_id:
            raise ValidationError("Choisissez soit une société facturée, soit un client externe, pas les deux.")

    @property
    def reste_a_payer(self):
        return max(self.total - self.montant_paye, ZERO)

    def recalculer(self):
        ht = self.lignes.aggregate(t=Sum("montant"))["t"] or ZERO
        if self.statut == "brouillon":
            self.taux_taxe = self.taxe.taux if self.taxe else ZERO
        base = (ht - self.remise) if self.est_avoir else max(ht - self.remise, ZERO)  # un avoir est négatif
        self.montant_ht = ht
        self.montant_taxe = arrondi(base * self.taux_taxe / 100)
        self.total = base + self.montant_taxe
        return self.total

    def maj_paiements(self):
        self.montant_paye = self.paiements.filter(statut="valide").aggregate(t=Sum("montant"))["t"] or ZERO
        if self.statut not in ("brouillon", "annulee"):
            self.statut = "payee" if self.montant_paye >= self.total else ("partielle" if self.montant_paye > 0 else "non_payee")

    def save(self, *args, **kwargs):
        if self.pk and self.statut != "brouillon":
            champs = ("client_id", "societe_cliente_id", "societe_emettrice_id", "remise", "taxe_id", "date")
            ancien = Facture.objects.filter(pk=self.pk).values(*champs).first()
            if ancien and tuple(ancien[c] for c in champs) != tuple(getattr(self, c) for c in champs):
                raise ValidationError("Facture validée : modification interdite. Établissez un avoir.")
        super().save(*args, **kwargs)

    def valider(self, utilisateur):
        if self.statut != "brouillon":
            raise ValidationError("Seule une facture en brouillon peut être validée.")
        if not self.lignes.exists():
            raise ValidationError("La facture ne contient aucune ligne.")
        if not self.societe_emettrice_id:
            raise ValidationError("Choisissez la société émettrice avant de valider (son logo figurera sur la facture).")
        self.clean()
        with transaction.atomic():
            self.recalculer()
            self.numero = SequenceDocument.prochain_pour(
                ("avoir" if self.est_avoir else "facture") + f"-{self.societe_emettrice_id}",
                ("AV-" if self.est_avoir else "FAC-") + self.societe_emettrice.sigle.upper())
            self.statut, self.valide_par, self.valide_le = "non_payee", utilisateur, timezone.now()
            self.maj_paiements()
            self.save()
            for ligne in self.lignes.filter(deplacement__isnull=False).select_related("deplacement__demande"):
                demande = ligne.deplacement.demande
                if demande and not self.est_avoir:
                    demande.statut = "facturee"
                    demande.save(update_fields=["statut", "modifie_le"])
            JournalActivite.ecrire("validation", self, utilisateur, module="finances", nouvelle={"total": str(self.total)})

    def annuler(self, utilisateur, motif):
        """Annulation tracée. Si des paiements existent, il faut un avoir."""
        if not motif:
            raise ValidationError("Le motif d'annulation est obligatoire.")
        if self.statut == "annulee":
            raise ValidationError("Facture déjà annulée.")
        if self.montant_paye > 0:
            raise ValidationError("Des paiements sont enregistrés : établissez un avoir.")
        ancien = self.statut
        self.statut, self.motif_annulation = "annulee", motif
        super().save()
        JournalActivite.ecrire("annulation", self, utilisateur, module="finances", motif=motif,
                               ancienne={"statut": ancien}, nouvelle={"statut": "annulee"})

    def creer_avoir(self, utilisateur, motif):
        if self.statut in ("brouillon", "annulee"):
            raise ValidationError("Un avoir ne s'établit que sur une facture validée.")
        with transaction.atomic():
            avoir = Facture.objects.create(client=self.client, societe_cliente=self.societe_cliente,
                                           societe_emettrice=self.societe_emettrice, departement=self.departement, est_avoir=True,
                                           facture_origine=self, observations=f"Avoir sur {self.numero} : {motif}",
                                           cree_par=utilisateur)
            for l in self.lignes.all():
                LigneFacture.objects.create(facture=avoir, description=f"Avoir — {l.description}",
                                            quantite=l.quantite, prix_unitaire=-l.prix_unitaire)
            avoir.recalculer()
            avoir.save()
        return avoir


class LigneFacture(models.Model):
    facture = models.ForeignKey(Facture, on_delete=models.CASCADE, related_name="lignes")
    deplacement = models.ForeignKey("deplacements.Deplacement", null=True, blank=True, on_delete=models.PROTECT, related_name="lignes_facture")
    description = models.CharField(max_length=255)
    quantite = models.DecimalField("quantité", max_digits=10, decimal_places=2, default=1)
    prix_unitaire = models.DecimalField(**ARGENT)
    montant = models.DecimalField(**ARGENT, editable=False)

    class Meta:
        verbose_name = "ligne de facture"
        verbose_name_plural = "lignes de facture"

    def __str__(self):
        return self.description

    def clean(self):
        if self.facture_id and self.facture.statut != "brouillon":
            raise ValidationError("Facture validée : les lignes ne peuvent plus être modifiées.")

    def save(self, *args, **kwargs):
        self.montant = arrondi(self.quantite * self.prix_unitaire)
        super().save(*args, **kwargs)


class Paiement(Horodatage):
    STATUTS = [("valide", "Validé"), ("annule", "Annulé")]
    NATURES = [("total", "Paiement total"), ("avance", "Avance (acompte)"), ("solde", "Solde (reste payé)")]

    reference = models.CharField("référence", max_length=30, unique=True, editable=False)
    facture = models.ForeignKey(Facture, on_delete=models.PROTECT, related_name="paiements")
    nature = models.CharField("type de paiement", max_length=8, choices=NATURES, default="total", editable=False)
    payeur = models.CharField("payé par", max_length=150, blank=True, help_text="Nom de la personne qui a payé (facultatif).")
    reference_externe = models.CharField("n° de chèque / référence de la transaction", max_length=80, blank=True,
                                         help_text="Ex. : n° du chèque, référence MVola / Orange Money, n° du virement.")
    date = models.DateField(default=timezone.localdate)
    montant = models.DecimalField(**ARGENT, validators=[MinValueValidator(Decimal("0.01"))])
    mode = models.ForeignKey(ModePaiement, verbose_name="mode de paiement", on_delete=models.PROTECT)
    justificatif = models.FileField(upload_to="paiements/%Y/%m/", blank=True)
    responsable = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    statut = models.CharField(max_length=10, choices=STATUTS, default="valide")
    observations = models.TextField(blank=True)

    class Meta:
        verbose_name = "paiement"
        ordering = ["-date"]

    def __str__(self):
        return f"{self.reference} — {self.montant:,.0f} Ar".replace(",", " ")

    @property
    def client(self):
        return self.facture.client

    def clean(self):
        if self.facture_id:
            f = self.facture
            if f.statut == "annulee":
                raise ValidationError("Paiement impossible sur une facture annulée.")
            deja = f.paiements.filter(statut="valide").exclude(pk=self.pk).aggregate(t=Sum("montant"))["t"] or ZERO
            if self.montant and deja + self.montant > f.total:
                raise ValidationError({"montant": f"Le paiement dépasse le reste à payer ({f.total - deja:,.0f} Ar).".replace(",", " ")})

    def calculer_nature(self):
        """Total d'un coup, avance (il restera à payer) ou solde (dernier paiement après des avances)."""
        f = self.facture
        deja = f.paiements.filter(statut="valide").exclude(pk=self.pk).aggregate(t=Sum("montant"))["t"] or ZERO
        if f.statut != "brouillon" and deja + (self.montant or ZERO) >= f.total:
            self.nature = "solde" if deja > 0 else "total"
        else:
            self.nature = "avance"
        return self.nature

    def save(self, *args, **kwargs):
        if not self.reference:
            self.reference = SequenceDocument.prochain("paiement")
        if self.statut == "valide" and self.facture_id:
            self.calculer_nature()
        with transaction.atomic():
            super().save(*args, **kwargs)
            f = Facture.objects.select_for_update().get(pk=self.facture_id)
            f.maj_paiements()
            Facture.objects.filter(pk=f.pk).update(montant_paye=f.montant_paye, statut=f.statut)


class CategorieDepense(models.Model):
    nom = models.CharField(max_length=60, unique=True)
    cout_exploitation = models.BooleanField("compte dans le coût d'exploitation", default=True)

    class Meta:
        verbose_name = "catégorie de dépense"
        verbose_name_plural = "catégories de dépense"
        ordering = ["nom"]

    def __str__(self):
        return self.nom


class Depense(Horodatage):
    SOURCES = [("manuel", "Saisie manuelle"), ("ravitaillement", "Ravitaillement"), ("entretien", "Entretien / réparation"),
               ("assurance", "Assurance"), ("visite", "Visite technique"), ("incident", "Incident")]

    date = models.DateField(default=timezone.localdate)
    categorie = models.ForeignKey(CategorieDepense, verbose_name="catégorie", on_delete=models.PROTECT)
    vehicule = models.ForeignKey(Vehicule, verbose_name="véhicule", on_delete=models.PROTECT, related_name="depenses")
    chauffeur = models.ForeignKey(Chauffeur, null=True, blank=True, on_delete=models.SET_NULL)
    deplacement = models.ForeignKey("deplacements.Deplacement", null=True, blank=True, on_delete=models.SET_NULL)
    montant = models.DecimalField(**ARGENT, validators=[MinValueValidator(Decimal("0.01"))])
    fournisseur = models.CharField(max_length=150, blank=True)
    mode_paiement = models.ForeignKey(ModePaiement, null=True, blank=True, on_delete=models.PROTECT)
    justificatif = models.FileField(upload_to="depenses/%Y/%m/", blank=True)
    responsable = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    # Lien vers l'opération d'origine : une même opération ne crée jamais deux dépenses.
    source = models.CharField(max_length=15, choices=SOURCES, default="manuel")
    source_id = models.PositiveBigIntegerField(null=True, blank=True, editable=False)
    observations = models.TextField(blank=True)

    class Meta:
        verbose_name = "dépense"
        ordering = ["-date"]
        constraints = [
            models.UniqueConstraint(fields=["source", "source_id"], condition=Q(source_id__isnull=False),
                                    name="depense_une_par_operation_source")
        ]

    def __str__(self):
        return f"{self.categorie} — {self.vehicule.immatriculation} — {self.montant:,.0f} Ar".replace(",", " ")


class MouvementCaisse(Horodatage):
    """
    Une entrée ou une sortie d'argent de la caisse.
    Créé automatiquement pour un paiement de facture (entrée), une dépense (sortie) ou une recharge de carte
    carburant effectuée (sortie) ; saisi à la main pour le reste (apport, retrait en banque, avance…).
    """
    SENS = [("entree", "Entrée d'argent"), ("sortie", "Sortie d'argent")]
    SOURCES = [("manuel", "Saisie manuelle"), ("paiement", "Paiement de facture"), ("depense", "Dépense"),
               ("rechargement", "Recharge de carte carburant")]
    CATEGORIES = ["Solde d'ouverture", "Paiement de facture", "Apport", "Remboursement", "Dépense", "Recharge carte carburant",
                  "Retrait en banque", "Dépôt en banque", "Avance au chauffeur", "Salaire", "Achat divers", "Autre"]

    numero = models.CharField("numéro", max_length=30, unique=True, editable=False)
    date = models.DateField(default=timezone.localdate)
    sens = models.CharField("entrée ou sortie", max_length=6, choices=SENS, db_index=True)
    montant = models.DecimalField(**ARGENT, validators=[MinValueValidator(Decimal("0.01"))])
    categorie = models.CharField("catégorie", max_length=60, default="Autre")
    libelle = models.CharField("libellé", max_length=255)
    mode = models.ForeignKey(ModePaiement, verbose_name="mode de paiement", null=True, blank=True, on_delete=models.PROTECT)
    societe = models.ForeignKey(Societe, verbose_name="société", null=True, blank=True, on_delete=models.PROTECT)
    beneficiaire = models.CharField("payé par / payé à", max_length=150, blank=True)
    justificatif = models.FileField(upload_to="caisse/%Y/%m/", blank=True)
    responsable = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    source = models.CharField("origine", max_length=12, choices=SOURCES, default="manuel", editable=False, db_index=True)
    source_id = models.PositiveBigIntegerField(null=True, blank=True, editable=False)
    observations = models.TextField(blank=True)

    class Meta:
        verbose_name = "mouvement de caisse"
        verbose_name_plural = "mouvements de caisse"
        ordering = ["-date", "-pk"]
        constraints = [models.UniqueConstraint(fields=["source", "source_id"], condition=Q(source_id__isnull=False),
                                               name="caisse_source_unique")]

    def __str__(self):
        signe = "+" if self.sens == "entree" else "−"
        return f"{self.numero} — {signe} {self.montant:,.0f} Ar — {self.libelle}".replace(",", " ")

    @property
    def automatique(self):
        return self.source != "manuel"

    @property
    def montant_signe(self):
        return self.montant if self.sens == "entree" else -self.montant

    def clean(self):
        if self.pk and self.source != "manuel" and not getattr(self, "_synchro", False):
            raise ValidationError("Mouvement créé automatiquement : modifiez plutôt le paiement, la dépense ou la recharge d'origine.")

    def save(self, *args, **kwargs):
        if not self.numero:
            self.numero = SequenceDocument.prochain("caisse")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.source != "manuel" and not getattr(self, "_synchro", False):
            raise ValidationError("Mouvement automatique : supprimez ou annulez plutôt le paiement ou la dépense d'origine.")
        return super().delete(*args, **kwargs)

    @classmethod
    def solde(cls, jusquau=None, **filtres):
        qs = cls.objects.filter(**filtres)
        if jusquau:
            qs = qs.filter(date__lte=jusquau)
        e = qs.filter(sens="entree").aggregate(t=Sum("montant"))["t"] or ZERO
        s = qs.filter(sens="sortie").aggregate(t=Sum("montant"))["t"] or ZERO
        return e - s


def synchroniser_caisse(source, obj, actif, **valeurs):
    """Crée, met à jour ou retire le mouvement de caisse lié à un paiement, une dépense ou une recharge."""
    m = MouvementCaisse.objects.filter(source=source, source_id=obj.pk).first()
    if not actif:
        if m:
            m._synchro = True
            m.delete()
        return None
    if m is None:
        m = MouvementCaisse(source=source, source_id=obj.pk)
    for k, v in valeurs.items():
        setattr(m, k, v)
    m._synchro = True
    m.save()
    return m
