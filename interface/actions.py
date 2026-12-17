"""Boutons métier des fiches (validation humaine, circuits d'approbation)."""
from django.utils.timezone import localtime
from dataclasses import dataclass
from typing import Callable

from django.core.exceptions import ValidationError
from django.db import transaction

from core.models import JournalActivite


@dataclass
class Action:
    nom: str
    libelle: str
    icone: str
    style: str           # primaire, succes, danger, neutre
    perm: str            # permission Django requise
    visible: Callable    # obj -> bool
    executer: Callable   # (request, obj) -> message
    motif: bool = False  # demande un motif (texte) avant d'exécuter
    confirmation: str = ""


def _statut(obj, nouveau, user, motif=""):
    ancien = obj.statut
    obj.statut = nouveau
    obj.save()
    action = {"refusee": "refus", "annulee": "annulation"}.get(nouveau, "validation")
    JournalActivite.ecrire(action, obj, user, ancienne={"statut": ancien}, nouvelle={"statut": nouveau}, motif=motif)


def _responsables():
    from django.contrib.auth import get_user_model
    from django.db.models import Q
    return get_user_model().objects.filter(Q(groups__name__in=["Gestionnaire du parc", "Administrateur"]) | Q(is_superuser=True),
                                           is_active=True).distinct()


def _notifier(destinataires, titre, message, lien, priorite="info"):
    from core.models import Notification
    Notification.envoyer(destinataires, titre, message, priorite=priorite, lien=lien, categorie="deplacements")


# --- Demandes de déplacement -------------------------------------------------
def soumettre_demande(request, d):
    d.full_clean()
    _statut(d, "en_attente", request.user)
    urgent = d.type_course == "urgence"
    _notifier(_responsables().exclude(pk=request.user.pk),
              f"{'URGENCE — ' if urgent else ''}Nouvelle demande de déplacement {d.numero}",
              f"{d.trajet}, départ le {localtime(d.depart_prevu):%d/%m/%Y %H:%M}", f"/m/demandes/{d.pk}/",
              "urgent" if urgent else "attention")
    return "Demande envoyée à l'administrateur pour validation : vous serez prévenu(e) dès qu'elle est approuvée."


def approuver_demande(request, d):
    from deplacements.models import Reservation

    with transaction.atomic():
        if d.vehicule_demande_id:
            r = Reservation(demande=d, vehicule=d.vehicule_demande, chauffeur=d.chauffeur,
                            debut=d.depart_prevu, fin=d.retour_prevu, cree_par=request.user)
            r.full_clean()
            r.save()
            _statut(d, "reservee", request.user)
            _notifier([d.demandeur], f"Demande {d.numero} approuvée", f"Véhicule réservé : {d.vehicule_demande}", f"/m/demandes/{d.pk}/")
            return "Demande approuvée : véhicule réservé et planning mis à jour."
        _statut(d, "approuvee", request.user)
        _notifier([d.demandeur], f"Demande {d.numero} approuvée", "Le véhicule sera attribué par le gestionnaire.", f"/m/demandes/{d.pk}/")
    return "Demande approuvée. Choisissez un véhicule pour la réserver."


def refuser_demande(request, d):
    d.motif_refus = request.POST.get("motif", "")
    _statut(d, "refusee", request.user, d.motif_refus)
    _notifier([d.demandeur], f"Demande {d.numero} refusée", d.motif_refus or "Sans motif précisé.", f"/m/demandes/{d.pk}/", "attention")
    return "Demande refusée."


AVANT_DEPART = ("brouillon", "en_attente", "approuvee", "reservee")


def _annulable(d):
    dep = getattr(d, "deplacement", None) if hasattr(d, "deplacement") else None
    return d.statut in AVANT_DEPART and dep is None


def annuler_demande(request, d):
    """Imprévu : la course n'a plus lieu. Les réservations sont annulées et la voiture est libérée."""
    motif = request.POST.get("motif", "").strip()
    if not motif:
        raise ValidationError("Écrivez la raison de l'annulation dans la case « Motif » (ex. : rendez-vous reporté).")
    with transaction.atomic():
        for r in d.reservations.filter(statut="active"):
            r.statut = "annulee"
            r.observations = (r.observations + "\n" if r.observations else "") + f"Annulée : {motif}"
            r.save()
        _statut(d, "annulee", request.user, motif)
        d.factures.filter(statut="brouillon", montant_paye=0).update(statut="annulee")
    _notifier([d.demandeur], f"Demande {d.numero} annulée", motif, f"/m/demandes/{d.pk}/", "attention")
    return "Demande annulée : la voiture et le chauffeur sont de nouveau libres."


def annuler_reservation(request, r):
    """Libère la voiture sans supprimer la demande : elle repasse « En attente » pour choisir un autre véhicule."""
    motif = request.POST.get("motif", "").strip()
    if not motif:
        raise ValidationError("Écrivez la raison dans la case « Motif » (ex. : véhicule tombé en panne).")
    with transaction.atomic():
        r.statut = "annulee"
        r.observations = (r.observations + "\n" if r.observations else "") + f"Annulée : {motif}"
        r.save()
        JournalActivite.ecrire("annulation", r, request.user, motif=motif)
        d = r.demande
        if d and d.statut == "reservee" and not d.reservations.filter(statut="active").exists():
            _statut(d, "en_attente", request.user, f"Réservation annulée : {motif}")
            _notifier(_responsables(), f"Demande {d.numero} : véhicule à réattribuer", motif, f"/m/demandes/{d.pk}/", "attention")
            return "Réservation annulée : la voiture est libérée et la demande attend un autre véhicule."
    return "Réservation annulée : la voiture est libérée."


def _facturable(d):
    dep = getattr(d, "deplacement", None)
    return (d.statut in ("retour", "validee") and dep is not None and dep.cout is not None
            and not d.factures.exclude(statut__in=["annulee", "brouillon"]).exists())


def _lignes_reelles(f, d, dep):
    from finances.models import LigneFacture

    f.lignes.all().delete()
    LigneFacture.objects.create(facture=f, deplacement=dep, quantite=dep.distance_reelle, prix_unitaire=dep.tarif_km_applique,
                                description=f"Déplacement {d.trajet} du {localtime(dep.depart_reel):%d/%m/%Y}, "
                                            f"véhicule {dep.vehicule.immatriculation} (kilomètres parcourus)")
    if dep.frais_supplementaires:
        LigneFacture.objects.create(facture=f, quantite=1, prix_unitaire=dep.frais_supplementaires,
                                    description="Frais supplémentaires du déplacement")


def _peut_facturer(d):
    if not d.societe_id:
        raise ValidationError(f"Demande {d.numero} : indiquez d'abord « au nom de la société » (Modifier la demande).")
    if not d.societe_facturee_id and not d.client_id:
        raise ValidationError(f"Demande {d.numero} : indiquez d'abord la société facturée ou le client externe (Modifier la demande).")


def facture_estimee(d, utilisateur):
    """Dès l'enregistrement de la demande : facture en brouillon, avec le montant estimé (mise à jour au retour)."""
    from finances.models import Facture, LigneFacture

    if d.statut in ("annulee", "refusee") or d.factures.exclude(statut="annulee").exists():
        return None
    try:
        _peut_facturer(d)
    except ValidationError:
        return None
    tarif = d.tarif_km if d.tarif_km is not None else (d.vehicule_demande.tarif_applicable if d.vehicule_demande_id else 0)
    with transaction.atomic():
        f = Facture.objects.create(societe_emettrice=d.societe, societe_cliente=d.societe_facturee, client=d.client,
                                   departement=d.departement, demande=d, cree_par=utilisateur,
                                   observations=f"Demande {d.numero} — {d.trajet}. Montant estimé : il sera remplacé par les "
                                                "kilomètres réels au retour de la course.")
        LigneFacture.objects.create(facture=f, quantite=d.distance_estimee or 0, prix_unitaire=tarif or 0,
                                    description=f"Course {d.trajet} du {localtime(d.depart_prevu):%d/%m/%Y} — estimation "
                                                "(mise à jour automatique au retour)")
        f.recalculer()
        f.save()
        JournalActivite.ecrire("creation", f, utilisateur, module="finances", motif=f"Facture préparée dès la demande {d.numero}")
    return f


def facturer_course(d, utilisateur):
    """Facture d'une course terminée : met à jour la facture brouillon de la demande avec les km réels, ou la crée."""
    from finances.models import Facture

    brouillon = d.factures.filter(statut="brouillon").order_by("-pk").first()
    if not brouillon and d.factures.exclude(statut="annulee").exists():
        raise ValidationError(f"La demande {d.numero} a déjà une facture validée.")
    dep = getattr(d, "deplacement", None)
    if dep is None or dep.cout is None:
        raise ValidationError(f"Demande {d.numero} : le retour (kilométrage) n'est pas encore enregistré.")
    _peut_facturer(d)
    with transaction.atomic():
        if brouillon:
            f = brouillon
            f.societe_emettrice, f.societe_cliente, f.client = d.societe, d.societe_facturee, d.client
            f.observations = f"Demande {d.numero} — {d.trajet}"
            motif = f"Facture mise à jour avec les km réels ({d.numero})"
        else:
            f = Facture.objects.create(societe_emettrice=d.societe, societe_cliente=d.societe_facturee, client=d.client,
                                       departement=d.departement, demande=d, cree_par=utilisateur,
                                       observations=f"Demande {d.numero} — {d.trajet}")
            motif = f"Facture préparée depuis {d.numero}"
        f.save()
        _lignes_reelles(f, d, dep)
        f.recalculer()
        f.save()
        JournalActivite.ecrire("modification" if brouillon else "creation", f, utilisateur, module="finances", motif=motif)
    return f


def preparer_facture(request, d):
    """Facture en brouillon : émise au nom de la société de la demande, adressée à la société facturée."""
    f = facturer_course(d, request.user)
    request.session["fm_facture_creee"] = f.pk
    return f"Facture préparée en brouillon ({f.total:,.0f} Ar) : vérifiez-la dans Facturation puis validez-la.".replace(",", " ")


# --- Carburant ---------------------------------------------------------------
def valider_ravitaillement(request, r, force=False):
    from carburant.services import valider_ravitaillement as valider

    if force:
        r.anomalies_verifiees = True
        r.save(update_fields=["anomalies_verifiees"])
    valider(r, request.user)
    return "Ravitaillement validé : carte débitée et kilométrage mis à jour."


def soumettre_recharge(request, d):
    from django.contrib.auth.models import User
    from django.db.models import Q

    _statut(d, "en_attente", request.user)
    chefs = User.objects.filter(Q(is_superuser=True) | Q(groups__permissions__codename="approuver_demanderechargement"),
                                is_active=True).distinct()
    _notifier(chefs, f"Recharge à valider : carte {d.carte.numero}",
              f"{d.numero} — {(d.montant_valide or d.montant_propose):,.0f} Ar demandés par {request.user}.".replace(",", " "),
              f"/m/rechargements/{d.pk}/", priorite="attention")
    return "Demande de rechargement envoyée : l'administrateur doit la valider avant que l'argent sorte."


def approuver_recharge(request, d):
    if d.montant_valide is None:
        d.montant_valide = d.montant_propose
    d.responsable = request.user
    _statut(d, "approuvee", request.user)
    return "Rechargement approuvé. Confirmez-le quand la recharge réelle est faite."


def refuser_recharge(request, d):
    _statut(d, "refusee", request.user, request.POST.get("motif", ""))
    return "Demande de rechargement refusée."


def confirmer_recharge(request, d):
    from carburant.services import confirmer_recharge as confirmer

    confirmer(d, request.user)
    return (f"Recharge confirmée : le solde de la carte est à jour et {(d.montant_valide or d.montant_propose):,.0f} Ar "
            "sont sortis de la caisse.").replace(",", " ")


# --- Évaluations et factures --------------------------------------------------
def valider_evaluation(request, e):
    e.valider(request.user)
    return f"Évaluation validée : {e.note_finale}/100 — {e.appreciation}."


def valider_facture(request, f):
    f.valider(request.user)
    return f"Facture validée sous le numéro {f.numero}."


def annuler_facture(request, f):
    """Facture validée mais fausse, sans paiement : annulée (tracée), la course redevient facturable."""
    f.annuler(request.user, request.POST.get("motif", "").strip())
    for ligne in f.lignes.filter(deplacement__isnull=False).select_related("deplacement__demande"):
        d = ligne.deplacement.demande
        if d and d.statut == "facturee":
            d.statut = "retour"
            d.save(update_fields=["statut", "modifie_le"])
    return f"Facture {f.numero} annulée. Vous pouvez préparer une nouvelle facture corrigée."


def creer_avoir(request, f):
    """Facture déjà payée (en partie) : un avoir en brouillon reprend les lignes en négatif."""
    motif = request.POST.get("motif", "").strip()
    if not motif:
        raise ValidationError("Écrivez la raison de l'avoir dans la case « Motif ».")
    avoir = f.creer_avoir(request.user, motif)
    request.session["fm_facture_creee"] = avoir.pk
    return "Avoir préparé en brouillon : vérifiez-le puis validez-le."


A = Action
ACTIONS = {a.nom: a for a in [
    A("annuler_facture", "Annuler la facture", "ban", "danger", "finances.change_facture",
      lambda o: o.statut not in ("brouillon", "annulee") and not o.montant_paye, annuler_facture, motif=True,
      confirmation="Annuler cette facture ? Elle restera visible, marquée « Annulée »."),
    A("creer_avoir", "Faire un avoir", "undo-2", "danger", "finances.change_facture",
      lambda o: o.statut not in ("brouillon", "annulee") and not o.est_avoir and o.montant_paye, creer_avoir, motif=True,
      confirmation="Préparer un avoir sur cette facture ?"),
    A("soumettre_demande", "Envoyer pour validation", "send", "primaire", "deplacements.change_demandedeplacement",
      lambda o: o.statut == "brouillon", soumettre_demande),
    A("approuver_demande", "Approuver", "check", "succes", "deplacements.approuver_demandedeplacement",
      lambda o: o.statut == "en_attente", approuver_demande, confirmation="Approuver cette demande ?"),
    A("refuser_demande", "Refuser", "x", "danger", "deplacements.approuver_demandedeplacement",
      lambda o: o.statut in ("brouillon", "en_attente"), refuser_demande, motif=True),
    A("annuler_demande", "Annuler la course", "ban", "danger", "deplacements.change_demandedeplacement",
      _annulable, annuler_demande, motif=True, confirmation="Annuler cette course ? La voiture sera libérée."),
    A("annuler_reservation", "Annuler la réservation", "ban", "danger", "deplacements.change_reservation",
      lambda o: o.statut == "active" and not (o.demande_id and hasattr(o.demande, "deplacement")), annuler_reservation,
      motif=True, confirmation="Annuler cette réservation ? La voiture sera libérée."),
    A("preparer_facture", "Préparer la facture", "receipt", "primaire", "finances.add_facture",
      _facturable, preparer_facture),
    A("valider_ravitaillement", "Valider", "check", "succes", "carburant.change_ravitaillement",
      lambda o: o.statut == "brouillon", valider_ravitaillement),
    A("valider_ravitaillement_force", "J'ai vérifié les anomalies : valider", "shield-check", "neutre",
      "carburant.change_ravitaillement", lambda o: o.statut == "brouillon" and bool(o.anomalies),
      lambda req, o: valider_ravitaillement(req, o, force=True), confirmation="Confirmer que les anomalies ont été vérifiées ?"),
    A("soumettre_recharge", "Envoyer pour approbation", "send", "primaire", "carburant.change_demanderechargement",
      lambda o: o.statut == "brouillon", soumettre_recharge),
    A("approuver_recharge", "Approuver", "check", "succes", "carburant.approuver_demanderechargement",
      lambda o: o.statut in ("brouillon", "en_attente"), approuver_recharge),
    A("refuser_recharge", "Refuser", "x", "danger", "carburant.approuver_demanderechargement",
      lambda o: o.statut in ("brouillon", "en_attente"), refuser_recharge, motif=True),
    A("confirmer_recharge", "Confirmer la recharge réelle", "battery-full", "succes", "carburant.approuver_demanderechargement",
      lambda o: o.statut == "approuvee", confirmer_recharge,
      confirmation="La recharge a-t-elle réellement été faite ? Le montant sortira de la caisse."),
    A("valider_evaluation", "Valider l'évaluation", "badge-check", "succes", "evaluations.valider_evaluation",
      lambda o: o.statut == "brouillon", valider_evaluation, confirmation="Une évaluation validée ne se modifie plus. Continuer ?"),
    A("valider_facture", "Valider et numéroter", "stamp", "succes", "finances.valider_facture",
      lambda o: o.statut == "brouillon", valider_facture, confirmation="Une facture validée ne se modifie plus. Continuer ?"),
]}


def executer(nom, request, obj):
    action = ACTIONS[nom]
    if not request.user.has_perm(action.perm):
        raise ValidationError("Vous n'avez pas le droit d'effectuer cette action.")
    if not action.visible(obj):
        raise ValidationError("Cette action n'est plus possible pour cet élément.")
    # Pas de transaction globale : une validation refusée doit conserver les anomalies détectées
    # (chaque opération financière a sa propre transaction atomique dans les services).
    return action.executer(request, obj)
