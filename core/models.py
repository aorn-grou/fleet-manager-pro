"""
Module central : paramètres, services, numérotation, journal des activités,
documents, notifications, propositions automatiques et validations.

Rôles et permissions : on utilise le système intégré de Django
(auth.Group = rôle, auth.Permission = permission, liaisons user↔groupe et
groupe↔permission). Voir la commande `python manage.py init_roles`.
"""
from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.utils import timezone


class Horodatage(models.Model):
    """Champs communs : qui a créé, quand, dernière modification."""

    cree_le = models.DateTimeField("créé le", auto_now_add=True)
    modifie_le = models.DateTimeField("modifié le", auto_now=True)
    cree_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, verbose_name="créé par", null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+", editable=False,
    )

    class Meta:
        abstract = True


# --------------------------------------------------------------------------
# Paramètres (settings) et entreprise
# --------------------------------------------------------------------------
class Entreprise(models.Model):
    """Coordonnées de l'entreprise (une seule ligne), utilisées sur les factures."""

    nom = models.CharField(max_length=150, default="Madagascar Medical Technology")
    sigle = models.CharField(max_length=30, default="MMT", blank=True)
    logo = models.ImageField(upload_to="entreprise/", blank=True)
    adresse = models.TextField(blank=True)
    telephone = models.CharField(max_length=60, blank=True)
    email = models.EmailField(blank=True)
    nif = models.CharField("NIF", max_length=40, blank=True)
    stat = models.CharField("STAT", max_length=40, blank=True)
    rcs = models.CharField("RCS", max_length=60, blank=True)

    class Meta:
        verbose_name = "entreprise"
        verbose_name_plural = "entreprise"

    def __str__(self):
        return self.nom

    def save(self, *args, **kwargs):
        self.pk = 1  # une seule entreprise
        super().save(*args, **kwargs)

    @classmethod
    def actuelle(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class Societe(Horodatage):
    """Société du groupe : propriétaire de véhicules, employeur de chauffeurs, émettrice ou destinataire de factures."""

    nom = models.CharField(max_length=150, unique=True)
    sigle = models.CharField(max_length=20, unique=True, help_text="Utilisé dans les numéros de facture (ex. IMM).")
    logo = models.ImageField(upload_to="societes/", blank=True)
    slogan = models.CharField(max_length=150, blank=True)
    adresse = models.TextField(blank=True)
    telephone = models.CharField("téléphone", max_length=60, blank=True)
    email = models.EmailField("e-mail", blank=True)
    nif = models.CharField("NIF", max_length=40, blank=True)
    stat = models.CharField("STAT", max_length=40, blank=True)
    rcs = models.CharField("RCS", max_length=60, blank=True)
    banque = models.CharField("coordonnées bancaires", max_length=200, blank=True)
    couleur = models.CharField("couleur principale", max_length=7, default="#2563EB", help_text="Code couleur, ex. #1E40AF.")
    active = models.BooleanField(default=True)

    class Meta:
        verbose_name = "société"
        ordering = ["nom"]

    def __str__(self):
        return self.nom if self.nom.upper().startswith(self.sigle.upper()) else f"{self.sigle} — {self.nom}"


class Parametre(models.Model):
    """Paramètre métier configurable par l'administrateur (jamais codé en dur)."""

    cle = models.SlugField("clé", max_length=80, unique=True)
    valeur = models.JSONField("valeur")
    description = models.CharField(max_length=255, blank=True)
    modifie_le = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "paramètre"
        ordering = ["cle"]

    def __str__(self):
        return self.cle

    # Valeurs par défaut utilisées si le paramètre n'a pas encore été créé.
    DEFAUTS = {
        "alertes_jours_expiration": [30, 15, 7, 1],
        "ravitaillements_intervalle_min_heures": 6,
        "surconsommation_tolerance_pct": 25,
        "variation_prix_carburant_pct": 15,
        "bloquer_vehicule_documents_expires": True,
    }

    @classmethod
    def get(cls, cle, defaut=None):
        try:
            return cls.objects.get(cle=cle).valeur
        except cls.DoesNotExist:
            return cls.DEFAUTS.get(cle, defaut)


class Departement(Horodatage):
    nom = models.CharField(max_length=120, unique=True)
    code = models.CharField(max_length=20, blank=True)
    responsable = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    actif = models.BooleanField(default=True)

    class Meta:
        verbose_name = "service / département"
        verbose_name_plural = "services / départements"
        ordering = ["nom"]

    def __str__(self):
        return self.nom


class Prestataire(Horodatage):
    """Fournisseurs et collaborateurs externes : carburant, assurance, garages, pièces, GPS…"""
    TYPES = [("carburant", "Carburant"), ("assurance", "Assurance"), ("concessionnaire", "Concessionnaire / garage"),
             ("pieces", "Vente ou importation de pièces"), ("gps", "GPS / géolocalisation"), ("autre", "Autre")]

    nom = models.CharField(max_length=120, unique=True)
    type_prestation = models.CharField("type de prestation", max_length=20, choices=TYPES)
    contacts = models.TextField("noms et contacts", blank=True, help_text="Une personne par ligne : nom, téléphone, e-mail.")
    telephone = models.CharField("téléphone principal", max_length=40, blank=True)
    email = models.EmailField("e-mail", blank=True)
    site_web = models.CharField("site web", max_length=120, blank=True)
    lieu = models.CharField(max_length=150, blank=True)
    actif = models.BooleanField(default=True)
    observations = models.TextField(blank=True)

    class Meta:
        verbose_name = "prestataire"
        ordering = ["nom"]

    def __str__(self):
        return self.nom


# --------------------------------------------------------------------------
# Numérotation fiable et sans doublon
# --------------------------------------------------------------------------
class SequenceDocument(models.Model):
    """Compteur par type de document et par année (ex. FAC-2026-00001)."""

    code = models.CharField(max_length=20)
    annee = models.PositiveIntegerField()
    prefixe = models.CharField(max_length=20)
    dernier_numero = models.PositiveIntegerField(default=0)
    longueur = models.PositiveSmallIntegerField(default=5)

    class Meta:
        verbose_name = "séquence de numérotation"
        constraints = [models.UniqueConstraint(fields=["code", "annee"], name="sequence_unique_par_annee")]

    def __str__(self):
        return f"{self.prefixe}-{self.annee} ({self.dernier_numero})"

    PREFIXES = {
        "affectation": "AFF", "evaluation": "EVA", "demande": "DEP", "facture": "FAC",
        "avoir": "AV", "paiement": "PAI", "ravitaillement": "RAV", "rechargement": "REC",
        "incident": "INC", "transaction": "TRX", "caisse": "CAI",
    }

    @classmethod
    def prochain_pour(cls, code, prefixe):
        """Numéro suivant pour une séquence propre (ex. une par société émettrice)."""
        annee = timezone.localdate().year
        with transaction.atomic():
            seq, _ = cls.objects.select_for_update().get_or_create(code=code[:20], annee=annee, defaults={"prefixe": prefixe[:20]})
            seq.dernier_numero += 1
            seq.save(update_fields=["dernier_numero"])
            return f"{seq.prefixe}-{annee}-{seq.dernier_numero:0{seq.longueur}d}"

    @classmethod
    def prochain(cls, code):
        """Réserve le numéro suivant de façon atomique (verrou de ligne)."""
        annee = timezone.localdate().year
        with transaction.atomic():
            seq, _ = cls.objects.select_for_update().get_or_create(
                code=code, annee=annee,
                defaults={"prefixe": cls.PREFIXES.get(code, code[:3].upper())},
            )
            seq.dernier_numero += 1
            seq.save(update_fields=["dernier_numero"])
            return f"{seq.prefixe}-{annee}-{seq.dernier_numero:0{seq.longueur}d}"


# --------------------------------------------------------------------------
# Journal des activités (protégé contre les modifications)
# --------------------------------------------------------------------------
class JournalActivite(models.Model):
    ACTIONS = [
        ("connexion", "Connexion"), ("creation", "Création"), ("modification", "Modification"),
        ("suppression", "Suppression"), ("validation", "Validation"), ("refus", "Refus"),
        ("annulation", "Annulation"), ("archivage", "Archivage"), ("affectation", "Affectation"),
        ("proposition_acceptee", "Proposition acceptée"),
        ("proposition_corrigee", "Proposition corrigée"),
        ("proposition_refusee", "Proposition refusée"), ("importation", "Importation"), ("exportation", "Export Excel"),
        ("permission", "Modification des permissions"),
    ]

    date = models.DateTimeField(default=timezone.now, db_index=True)
    utilisateur = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    action = models.CharField(max_length=30, choices=ACTIONS, db_index=True)
    module = models.CharField(max_length=60, db_index=True)
    reference = models.CharField(max_length=120, blank=True)
    type_objet = models.ForeignKey(ContentType, null=True, blank=True, on_delete=models.SET_NULL)
    id_objet = models.CharField(max_length=40, blank=True)
    ancienne_valeur = models.JSONField(null=True, blank=True)
    nouvelle_valeur = models.JSONField(null=True, blank=True)
    motif = models.TextField(blank=True)
    adresse_ip = models.GenericIPAddressField(null=True, blank=True)

    class Meta:
        verbose_name = "événement du journal"
        verbose_name_plural = "journal des activités"
        ordering = ["-date"]
        indexes = [models.Index(fields=["type_objet", "id_objet"])]

    def __str__(self):
        return f"{timezone.localtime(self.date):%d/%m/%Y %H:%M} {self.get_action_display()} {self.module} {self.reference}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Le journal des activités ne peut pas être modifié.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Le journal des activités ne peut pas être supprimé.")

    @classmethod
    def ecrire(cls, action, objet=None, utilisateur=None, module="", reference="",
               ancienne=None, nouvelle=None, motif=""):
        from .middleware import utilisateur_courant, ip_courante

        utilisateur = utilisateur or utilisateur_courant()
        if utilisateur is not None and not getattr(utilisateur, "is_authenticated", False):
            utilisateur = None
        kwargs = dict(
            action=action, utilisateur=utilisateur, module=module, reference=reference,
            ancienne_valeur=ancienne, nouvelle_valeur=nouvelle, motif=motif, adresse_ip=ip_courante(),
        )
        if objet is not None:
            kwargs["type_objet"] = ContentType.objects.get_for_model(objet)
            kwargs["id_objet"] = str(objet.pk)
            kwargs["module"] = module or objet._meta.app_label
            kwargs["reference"] = reference or str(objet)[:120]
        return cls.objects.create(**kwargs)


# --------------------------------------------------------------------------
# Documents (stockage privé, lié à n'importe quel objet)
# --------------------------------------------------------------------------
class Document(Horodatage):
    TYPES = [
        ("carte_grise", "Carte grise"), ("assurance", "Attestation d'assurance"),
        ("visite", "Certificat de visite technique"), ("permis", "Permis de conduire"),
        ("facture", "Facture"), ("ticket", "Ticket / reçu"), ("photo", "Photo"),
        ("contrat", "Contrat"), ("autre", "Autre"),
    ]
    type_objet = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    id_objet = models.PositiveBigIntegerField()
    objet = GenericForeignKey("type_objet", "id_objet")
    type_document = models.CharField(max_length=20, choices=TYPES, default="autre")
    titre = models.CharField(max_length=200)
    fichier = models.FileField(upload_to="pieces/%Y/%m/")
    date_expiration = models.DateField(null=True, blank=True)
    observations = models.TextField(blank=True)

    class Meta:
        verbose_name = "document"
        ordering = ["-cree_le"]
        indexes = [models.Index(fields=["type_objet", "id_objet"])]

    def __str__(self):
        return self.titre


# --------------------------------------------------------------------------
# Notifications
# --------------------------------------------------------------------------
class Notification(models.Model):
    PRIORITES = [("info", "Information"), ("attention", "Attention"), ("urgent", "Urgent"), ("critique", "Critique")]

    destinataire = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    priorite = models.CharField(max_length=10, choices=PRIORITES, default="info")
    categorie = models.CharField(max_length=40, blank=True)
    titre = models.CharField(max_length=200)
    message = models.TextField(blank=True)
    lien = models.CharField(max_length=300, blank=True)
    # Empêche les notifications répétitives : une seule notification par clé et destinataire.
    cle_unicite = models.CharField(max_length=150, blank=True)
    lue = models.BooleanField(default=False)
    lue_le = models.DateTimeField(null=True, blank=True)
    cree_le = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "notification"
        ordering = ["lue", "-cree_le"]
        constraints = [
            models.UniqueConstraint(
                fields=["destinataire", "cle_unicite"], condition=~models.Q(cle_unicite=""),
                name="notification_sans_doublon",
            )
        ]

    def __str__(self):
        return self.titre

    @classmethod
    def envoyer(cls, destinataires, titre, message="", priorite="info", lien="", cle="", categorie=""):
        crees = []
        for user in destinataires:
            if cle and cls.objects.filter(destinataire=user, cle_unicite=cle).exists():
                continue
            crees.append(cls.objects.create(
                destinataire=user, titre=titre, message=message, priorite=priorite,
                lien=lien, cle_unicite=cle, categorie=categorie,
            ))
        return crees

    def marquer_lue(self):
        if not self.lue:
            self.lue, self.lue_le = True, timezone.now()
            self.save(update_fields=["lue", "lue_le"])


# --------------------------------------------------------------------------
# Automatisations : règles, propositions en brouillon, validations humaines
# --------------------------------------------------------------------------
class RegleAutomatisation(Horodatage):
    code = models.SlugField(max_length=60, unique=True)
    nom = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True)
    parametres = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = "règle d'automatisation"
        verbose_name_plural = "règles d'automatisation"

    def __str__(self):
        return self.nom


class PropositionAutomatique(Horodatage):
    """
    Cycle obligatoire (cahier des charges §2) :
    analyse → proposition en BROUILLON → vérification / modification
    (recalcul à chaque modification) → VALIDATION humaine → enregistrement
    → mise à jour des modules → journal.
    Une proposition n'est jamais appliquée sans validation humaine.
    """

    TYPES = [
        ("vehicule", "Proposition de véhicule"), ("chauffeur", "Proposition de chauffeur"),
        ("affectation", "Proposition d'affectation"), ("rechargement", "Demande de rechargement"),
        ("facture", "Facture"), ("evaluation", "Synthèse d'évaluation"),
        ("entretien", "Planning d'entretien"), ("rapport", "Rapport"),
        ("assurance", "Renouvellement d'assurance"), ("autre", "Autre"),
    ]
    STATUTS = [("brouillon", "Brouillon"), ("validee", "Validée"), ("refusee", "Refusée"), ("annulee", "Annulée")]

    type_proposition = models.CharField(max_length=20, choices=TYPES)
    statut = models.CharField(max_length=10, choices=STATUTS, default="brouillon", db_index=True)
    regle = models.ForeignKey(RegleAutomatisation, null=True, blank=True, on_delete=models.SET_NULL)
    type_objet = models.ForeignKey(ContentType, null=True, blank=True, on_delete=models.SET_NULL)
    id_objet = models.PositiveBigIntegerField(null=True, blank=True)
    objet = GenericForeignKey("type_objet", "id_objet")
    titre = models.CharField(max_length=200)
    donnees_proposees = models.JSONField("proposition initiale", default=dict)
    donnees_finales = models.JSONField("proposition après corrections", default=dict, blank=True)
    donnees_utilisees = models.JSONField("données utilisées", default=dict, blank=True)
    raisons = models.TextField("raisons de la suggestion", blank=True)
    infos_manquantes = models.JSONField("informations manquantes", default=list, blank=True)
    nb_recalculs = models.PositiveIntegerField(default=0)
    valide_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    decision_le = models.DateTimeField(null=True, blank=True)
    motif_decision = models.TextField(blank=True)

    class Meta:
        verbose_name = "proposition automatique"
        verbose_name_plural = "propositions automatiques"
        ordering = ["-cree_le"]

    def __str__(self):
        return f"{self.titre} ({self.get_statut_display()})"

    def _exiger_brouillon(self):
        if self.statut != "brouillon":
            raise ValidationError("Seule une proposition en brouillon peut être modifiée ou décidée.")

    def modifier(self, nouvelles_donnees, recalcul=None):
        """Correction par l'utilisateur, suivie d'un recalcul automatique."""
        self._exiger_brouillon()
        donnees = {**(self.donnees_finales or self.donnees_proposees), **nouvelles_donnees}
        if recalcul:
            donnees = recalcul(donnees)
        self.donnees_finales = donnees
        self.nb_recalculs += 1
        self.save(update_fields=["donnees_finales", "nb_recalculs", "modifie_le"])
        return donnees

    def valider(self, utilisateur, appliquer=None):
        """Validation définitive : `appliquer(donnees)` enregistre dans les modules."""
        self._exiger_brouillon()
        donnees = self.donnees_finales or self.donnees_proposees
        with transaction.atomic():
            if appliquer:
                appliquer(donnees)
            corrigee = bool(self.donnees_finales) and self.donnees_finales != self.donnees_proposees
            self.statut, self.valide_par, self.decision_le = "validee", utilisateur, timezone.now()
            self.save(update_fields=["statut", "valide_par", "decision_le", "modifie_le"])
            JournalActivite.ecrire(
                "proposition_corrigee" if corrigee else "proposition_acceptee", self, utilisateur,
                module="automatisations", ancienne=self.donnees_proposees, nouvelle=donnees,
            )

    def refuser(self, utilisateur, motif=""):
        self._exiger_brouillon()
        self.statut, self.valide_par, self.decision_le, self.motif_decision = (
            "refusee", utilisateur, timezone.now(), motif,
        )
        self.save()
        JournalActivite.ecrire("proposition_refusee", self, utilisateur, module="automatisations", motif=motif)


class DemandeApprobation(Horodatage):
    STATUTS = [("en_attente", "En attente"), ("approuvee", "Approuvée"), ("refusee", "Refusée"), ("annulee", "Annulée")]

    type_objet = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    id_objet = models.PositiveBigIntegerField()
    objet = GenericForeignKey("type_objet", "id_objet")
    etape = models.CharField(max_length=60, default="validation")
    permission_requise = models.CharField(max_length=100, blank=True)
    statut = models.CharField(max_length=12, choices=STATUTS, default="en_attente", db_index=True)
    demandeur = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL, related_name="+")
    approbateur = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    decision_le = models.DateTimeField(null=True, blank=True)
    commentaire = models.TextField(blank=True)

    class Meta:
        verbose_name = "demande d'approbation"
        verbose_name_plural = "demandes d'approbation"
        ordering = ["-cree_le"]

    def __str__(self):
        return f"{self.etape} — {self.get_statut_display()}"


class ModeleRapport(Horodatage):
    nom = models.CharField(max_length=150)
    type_rapport = models.CharField(max_length=60)
    filtres = models.JSONField(default=dict, blank=True)
    colonnes = models.JSONField(default=list, blank=True)
    partage = models.BooleanField(default=False)

    class Meta:
        verbose_name = "modèle de rapport"
        verbose_name_plural = "modèles de rapport"

    def __str__(self):
        return self.nom


class LotImportation(Horodatage):
    STATUTS = [
        ("analyse", "Analysé"), ("simule", "Simulé"), ("importe", "Importé"),
        ("echec", "Échec"), ("annule", "Annulé"),
    ]
    fichier = models.FileField(upload_to="imports/%Y/%m/")
    feuille = models.CharField(max_length=120, blank=True)
    type_donnees = models.CharField(max_length=40)
    statut = models.CharField(max_length=10, choices=STATUTS, default="analyse")
    correspondances = models.JSONField(default=dict, blank=True)
    nb_lignes = models.PositiveIntegerField(default=0)
    nb_importees = models.PositiveIntegerField(default=0)
    rapport_erreurs = models.JSONField(default=list, blank=True)
    confirme_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )

    class Meta:
        verbose_name = "importation"
        ordering = ["-cree_le"]

    def __str__(self):
        return f"{self.type_donnees} — {self.cree_le:%d/%m/%Y}"


# --------------------------------------------------------------------------
# Sécurité : question secrète et blocage des tentatives
# --------------------------------------------------------------------------
def normaliser_reponse(texte):
    """Ignore majuscules, accents et espaces en trop : « Éléphant » = « elephant »."""
    import unicodedata

    texte = unicodedata.normalize("NFKD", texte or "").encode("ascii", "ignore").decode()
    return " ".join(texte.lower().split())


class QuestionSecrete(models.Model):
    QUESTIONS = [
        "Quel est le nom de votre premier animal ?",
        "Dans quelle ville est née votre mère ?",
        "Quel est le nom de votre école primaire ?",
        "Quel est le prénom de votre meilleur ami d'enfance ?",
        "Quel est votre plat préféré ?",
        "Quel est le surnom que l'on vous donnait enfant ?",
    ]

    utilisateur = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="question_secrete")
    question = models.CharField(max_length=200)
    reponse_hash = models.CharField(max_length=200, editable=False)
    modifie_le = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "question secrète"
        verbose_name_plural = "questions secrètes"

    def __str__(self):
        return f"{self.utilisateur} — {self.question}"

    def definir_reponse(self, reponse):
        from django.contrib.auth.hashers import make_password

        self.reponse_hash = make_password(normaliser_reponse(reponse))

    def verifier(self, reponse):
        from django.contrib.auth.hashers import check_password

        return check_password(normaliser_reponse(reponse), self.reponse_hash)


class TentativeConnexion(models.Model):
    """Compte les échecs (connexion ou question secrète) et bloque temporairement."""

    cle = models.CharField(max_length=200, unique=True)
    echecs = models.PositiveSmallIntegerField(default=0)
    bloque_jusqua = models.DateTimeField(null=True, blank=True)
    derniere = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "tentative échouée"
        verbose_name_plural = "tentatives échouées"

    MAX_ECHECS = 5          # par compte
    MAX_ECHECS_IP = 20      # par adresse : plus large, car un bureau entier partage souvent la même adresse
    MINUTES_BLOCAGE = 15

    @classmethod
    def minutes_restantes(cls, cle):
        t = cls.objects.filter(cle=cle, bloque_jusqua__gt=timezone.now()).first()
        if not t:
            return 0
        return max(1, int((t.bloque_jusqua - timezone.now()).total_seconds() // 60) + 1)

    @classmethod
    def echec(cls, cle, maximum=None):
        maximum = maximum or (cls.MAX_ECHECS_IP if cle.startswith("ip:") else cls.MAX_ECHECS)
        t, _ = cls.objects.get_or_create(cle=cle)
        if t.bloque_jusqua and t.bloque_jusqua <= timezone.now():
            t.echecs = 0
            t.bloque_jusqua = None
        t.echecs += 1
        if t.echecs >= maximum:
            from datetime import timedelta

            t.bloque_jusqua = timezone.now() + timedelta(minutes=cls.MINUTES_BLOCAGE)
        t.save()
        return maximum - t.echecs if not t.bloque_jusqua else 0

    @classmethod
    def reussite(cls, cle):
        cls.objects.filter(cle=cle).delete()
