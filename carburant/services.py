"""Règles métier du carburant (déterministes, transactions atomiques)."""
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Avg, Sum
from django.utils import timezone

from core.models import JournalActivite, Parametre, SequenceDocument

from .models import CarteCarburant, DemandeRechargement, Ravitaillement, TransactionCarte


def enregistrer_transaction(carte, type_operation, montant, utilisateur=None, date=None,
                            vehicule=None, chauffeur=None, observations="", annule=None):
    """Seule porte d'entrée pour modifier un solde. Verrouille la carte pendant le calcul."""
    montant = Decimal(montant)
    if montant <= 0:
        raise ValidationError("Le montant doit être strictement positif.")
    with transaction.atomic():
        carte = CarteCarburant.objects.select_for_update().get(pk=carte.pk)
        if type_operation == "annulation":
            if annule is None:
                raise ValidationError("Indiquez la transaction à annuler.")
            if hasattr(annule, "annulee_par"):
                raise ValidationError("Cette transaction a déjà été annulée.")
            sens = -annule.sens
            montant = annule.montant
        else:
            sens = TransactionCarte.SENS_PAR_TYPE[type_operation]
        if carte.statut != "active" and sens < 0 and type_operation != "annulation":
            raise ValidationError("Carte non active : débit impossible.")
        avant = carte.solde_actuel
        apres = avant + sens * montant
        if apres < 0:
            raise ValidationError(
                f"Solde insuffisant : {avant:,.0f} Ar disponibles pour un débit de {montant:,.0f} Ar.".replace(",", " ")
            )
        trx = TransactionCarte.objects.create(
            reference=SequenceDocument.prochain("transaction"), carte=carte, type_operation=type_operation,
            date=date or timezone.now(), vehicule=vehicule or carte.vehicule, chauffeur=chauffeur,
            montant=montant, sens=sens, solde_avant=avant, solde_apres=apres,
            transaction_annulee=annule, utilisateur=utilisateur, observations=observations,
        )
        carte.solde_actuel = apres
        carte.save(update_fields=["solde_actuel", "modifie_le"])
        JournalActivite.ecrire(
            "creation", trx, utilisateur, module="carburant",
            ancienne={"solde": str(avant)}, nouvelle={"solde": str(apres)},
        )
    if sens < 0:
        verifier_seuil(carte)
    return trx


# ---------------------------------------------------------------------------
# Anomalies de ravitaillement (alertes explicatives, jamais bloquantes seules)
# ---------------------------------------------------------------------------
def detecter_anomalies(rav):
    v = rav.vehicule
    alertes = []
    if rav.quantite_litres > v.capacite_reservoir:
        alertes.append(f"Quantité ({rav.quantite_litres} L) supérieure à la capacité du réservoir ({v.capacite_reservoir} L).")
    if rav.type_carburant_id != v.type_carburant_id:
        alertes.append(f"Carburant « {rav.type_carburant} » différent de celui du véhicule « {v.type_carburant} ».")
    precedent = (Ravitaillement.objects.filter(vehicule=v, statut="valide", date__lt=rav.date)
                 .exclude(pk=rav.pk).order_by("-date").first())
    if precedent:
        if rav.kilometrage < precedent.kilometrage:
            alertes.append(f"Kilométrage ({rav.kilometrage}) inférieur au ravitaillement précédent ({precedent.kilometrage}).")
        heures = Parametre.get("ravitaillements_intervalle_min_heures", 6)
        if rav.date - precedent.date < timedelta(hours=heures):
            alertes.append(f"Ravitaillement à moins de {heures} h du précédent ({precedent.numero}).")
        distance = rav.kilometrage - precedent.kilometrage
        if rav.plein_complet and precedent.plein_complet and distance > 0 and v.conso_theorique:
            conso = rav.quantite_litres / distance * 100
            tolerance = Decimal(Parametre.get("surconsommation_tolerance_pct", 25))
            if conso > v.conso_theorique * (1 + tolerance / 100):
                alertes.append(f"Consommation élevée : {conso:.1f} L/100 km pour {v.conso_theorique} L/100 km théoriques "
                               "(à vérifier : trajet, charge, état mécanique — aucune responsabilité présumée).")
    elif rav.kilometrage < v.km_actuel:
        alertes.append(f"Kilométrage ({rav.kilometrage}) inférieur au kilométrage actuel du véhicule ({v.km_actuel}).")
    moyen = (Ravitaillement.objects.filter(type_carburant=rav.type_carburant, statut="valide",
                                           date__gte=rav.date - timedelta(days=60))
             .exclude(pk=rav.pk).aggregate(m=Avg("prix_litre"))["m"])
    if moyen:
        ecart = abs(rav.prix_litre - moyen) / moyen * 100
        if ecart > Decimal(Parametre.get("variation_prix_carburant_pct", 15)):
            alertes.append(f"Prix inhabituel : {rav.prix_litre:,.0f} Ar/L contre {moyen:,.0f} Ar/L en moyenne.".replace(",", " "))
    if rav.numero_ticket and Ravitaillement.objects.filter(numero_ticket=rav.numero_ticket).exclude(pk=rav.pk).exclude(statut="annule").exists():
        alertes.append(f"Le ticket n° {rav.numero_ticket} semble déjà enregistré.")
    if rav.carte_id and rav.carte.solde_actuel < (rav.montant or 0):
        alertes.append("Solde de la carte insuffisant pour ce ravitaillement.")
    return alertes


def valider_ravitaillement(rav, utilisateur):
    """Validation : déduit la carte (si utilisée), met à jour le kilométrage, journalise."""
    from deplacements.models import ReleveKilometrage

    if rav.statut != "brouillon":
        raise ValidationError("Seul un ravitaillement en brouillon peut être validé.")
    rav.calculer()
    rav.anomalies = detecter_anomalies(rav)
    if rav.anomalies and not rav.anomalies_verifiees:
        rav.save(update_fields=["anomalies", "montant"])
        raise ValidationError(["Anomalies à vérifier avant validation :"] + rav.anomalies)
    with transaction.atomic():
        if rav.carte_id:
            rav.transaction = enregistrer_transaction(
                rav.carte, "consommation", rav.montant, utilisateur, date=rav.date,
                vehicule=rav.vehicule, chauffeur=rav.chauffeur, observations=f"Ravitaillement {rav.numero}",
            )
        rav.statut = "valide"
        rav.save()
        v = rav.vehicule
        ReleveKilometrage.objects.create(vehicule=v, date=rav.date, kilometrage=rav.kilometrage,
                                         source="ravitaillement", reference=rav.numero, saisi_par=utilisateur)
        if rav.kilometrage > v.km_actuel:
            v.km_actuel = rav.kilometrage
            v.save(update_fields=["km_actuel", "modifie_le"])
        JournalActivite.ecrire("validation", rav, utilisateur, module="carburant")
        v.recalculer_conso()
    return rav


# ---------------------------------------------------------------------------
# Rechargements
# ---------------------------------------------------------------------------
def montant_recharge_propose(carte):
    """Proposition expliquée : moyenne des 3 derniers mois de consommation, sinon montant habituel."""
    debut = timezone.now() - timedelta(days=90)
    conso = (carte.transactions.filter(type_operation="consommation", date__gte=debut)
             .aggregate(t=Sum("montant"))["t"] or Decimal("0"))
    explications, manquantes = [], []
    if conso > 0:
        mensuel = (conso / 3).quantize(Decimal("1000"), ROUND_HALF_UP)
        base = max(mensuel - carte.solde_actuel + carte.seuil_minimal, Decimal("0"))
        explications.append(f"Consommation des 90 derniers jours : {conso:,.0f} Ar, soit {mensuel:,.0f} Ar/mois.".replace(",", " "))
    else:
        base = Decimal("0")
        manquantes.append("Aucune consommation enregistrée sur les 90 derniers jours.")
    if carte.montant_recharge_habituel and carte.montant_recharge_habituel > base:
        base = carte.montant_recharge_habituel
        explications.append(f"Montant habituel de recharge retenu : {base:,.0f} Ar.".replace(",", " "))
    if base <= 0:
        manquantes.append("Aucun montant habituel de recharge configuré pour cette carte.")
    return base, " ".join(explications), manquantes


def verifier_seuil(carte):
    """Alerte + brouillon de demande de rechargement, sans doublon."""
    from django.contrib.auth import get_user_model
    from core.models import Notification

    carte.refresh_from_db()
    if not carte.sous_seuil or carte.demandes_rechargement.filter(statut__in=DemandeRechargement.STATUTS_OUVERTS).exists():
        return None
    montant, explication, manquantes = montant_recharge_propose(carte)
    demande = DemandeRechargement.objects.create(
        carte=carte, vehicule=carte.vehicule, solde_au_moment=carte.solde_actuel, seuil_minimal=carte.seuil_minimal,
        montant_propose=montant, calcul_explique=explication + (" Manquant : " + " ".join(manquantes) if manquantes else ""),
        motif="Seuil minimal atteint",
    )
    from django.db.models import Q
    gestionnaires = get_user_model().objects.filter(Q(groups__name__in=["Responsable financier", "Gestionnaire du parc", "Administrateur"]) | Q(is_superuser=True), is_active=True).distinct()
    Notification.envoyer(
        gestionnaires, f"{carte} : solde sous le seuil minimal",
        f"Solde {carte.solde_actuel:,.0f} Ar. Demande {demande.numero} préparée en brouillon.".replace(",", " "),
        priorite="attention", cle=f"seuil-carte-{carte.pk}-{demande.pk}", categorie="carburant", lien=f"/m/rechargements/{demande.pk}/",
    )
    return demande


def confirmer_recharge(demande, utilisateur, montant_reel=None):
    """Le solde n'est mis à jour qu'à la confirmation de la recharge réelle."""
    if demande.statut != "approuvee":
        raise ValidationError("La demande doit être approuvée avant de confirmer la recharge.")
    montant = Decimal(montant_reel or demande.montant_valide or demande.montant_propose)
    with transaction.atomic():
        demande.transaction = enregistrer_transaction(demande.carte, "recharge", montant, utilisateur,
                                                      observations=f"Demande {demande.numero}")
        demande.montant_valide = montant
        demande.statut = "effectuee"
        demande.save()
        JournalActivite.ecrire("validation", demande, utilisateur, module="carburant")
    return demande
