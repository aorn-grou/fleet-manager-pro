"""Chiffres du tableau de bord — calculés uniquement à partir des données enregistrées."""
from datetime import timedelta
from decimal import Decimal

from django import template
from django.db.models import F, Q, Sum
from django.utils import timezone

register = template.Library()

COULEURS_STATUT = {"disponible": "#10B981", "reserve": "#6366F1", "en_deplacement": "#06B6D4",
                   "en_reparation": "#F59E0B", "immobilise": "#EF4444"}


def ar(v):
    return f"{(v or 0):,.0f} Ar".replace(",", " ")


@register.filter
def ariary(v):
    return ar(v)


@register.simple_tag(takes_context=True)
def tableau_de_bord(context):
    from carburant.models import CarteCarburant, Ravitaillement
    from deplacements.models import DemandeDeplacement
    from finances.models import Facture
    from maintenance.models import Incident, PoliceAssurance, VisiteTechnique
    from parc.models import Chauffeur, Vehicule

    user = context["request"].user
    peut = lambda perm: user.has_perm(perm)  # noqa: E731
    auj = timezone.localdate()
    dans30 = auj + timedelta(days=30)
    debut_mois = auj.replace(day=1)
    d = {"cartes": [], "alertes": [], "repartition": []}

    if peut("parc.view_vehicule"):
        vehicules = Vehicule.objects.exclude(statut="archive")
        total = vehicules.count()
        dispo = vehicules.filter(statut="disponible").count()
        d["cartes"].append({"t": "Véhicules", "v": total, "d": f"{dispo} disponible{'s' if dispo > 1 else ''}",
                            "c": "#2563EB", "u": "/admin/parc/vehicule/"})
        for code, libelle in Vehicule.STATUTS:
            if code == "archive":
                continue
            n = vehicules.filter(statut=code).count()
            if n:
                d["repartition"].append({"l": libelle, "n": n, "c": COULEURS_STATUT[code],
                                         "p": round(n * 100 / total, 1) if total else 0})
    if peut("parc.view_chauffeur"):
        ch = Chauffeur.objects.exclude(statut="archive")
        dispo = ch.filter(statut="disponible").count()
        d["cartes"].append({"t": "Chauffeurs", "v": ch.count(), "d": f"{dispo} disponible{'s' if dispo > 1 else ''}",
                            "c": "#6366F1", "u": "/admin/parc/chauffeur/"})
        for c in ch.filter(date_expiration_permis__isnull=False, date_expiration_permis__lte=dans30)[:10]:
            exp = c.date_expiration_permis < auj
            d["alertes"].append({"n": "urgent" if exp else "attention",
                                 "m": f"Permis de {c.nom} {c.prenom} {'expiré' if exp else 'expire'} le {c.date_expiration_permis:%d/%m/%Y}",
                                 "u": f"/admin/parc/chauffeur/{c.pk}/change/"})
    if peut("deplacements.view_demandedeplacement"):
        n = DemandeDeplacement.objects.filter(statut="en_attente").count()
        d["cartes"].append({"t": "Demandes en attente", "v": n, "d": "déplacements à valider", "c": "#F59E0B",
                            "u": "/admin/deplacements/demandedeplacement/?statut__exact=en_attente"})
    if peut("carburant.view_cartecarburant"):
        cartes = CarteCarburant.objects.filter(statut="active")
        solde = cartes.aggregate(s=Sum("solde_actuel"))["s"]
        bas = cartes.filter(solde_actuel__lte=F("seuil_minimal"))
        d["cartes"].append({"t": "Cartes carburant", "v": ar(solde), "d": f"{bas.count()} sous le seuil minimal",
                            "c": "#06B6D4", "u": "/admin/carburant/cartecarburant/"})
        for c in bas[:10]:
            d["alertes"].append({"n": "attention", "m": f"{c} : solde {ar(c.solde_actuel)} (seuil {ar(c.seuil_minimal)})",
                                 "u": f"/admin/carburant/cartecarburant/{c.pk}/change/"})
    if peut("carburant.view_ravitaillement"):
        mois = Ravitaillement.objects.filter(statut="valide", date__date__gte=debut_mois).aggregate(s=Sum("montant"))["s"]
        d["cartes"].append({"t": "Carburant ce mois", "v": ar(mois), "d": f"depuis le {debut_mois:%d/%m/%Y}",
                            "c": "#10B981", "u": "/admin/carburant/ravitaillement/"})
    if peut("finances.view_facture"):
        imp = Facture.objects.filter(statut__in=["non_payee", "partielle"])
        reste = sum((f.total - f.montant_paye for f in imp), Decimal("0"))
        d["cartes"].append({"t": "Factures impayées", "v": imp.count(), "d": f"reste à encaisser {ar(reste)}",
                            "c": "#EF4444", "u": "/admin/finances/facture/?statut__in=non_payee,partielle"})
    if peut("maintenance.view_policeassurance"):
        for a in PoliceAssurance.objects.filter(date_expiration__lte=dans30, renouvelle__isnull=True).exclude(
                pk__in=PoliceAssurance.objects.filter(renouvelle__isnull=False).values("renouvelle"))[:10]:
            exp = a.date_expiration < auj
            d["alertes"].append({"n": "urgent" if exp else "attention",
                                 "m": f"Assurance {a.vehicule.immatriculation} {'expirée' if exp else 'expire'} le {a.date_expiration:%d/%m/%Y}",
                                 "u": f"/admin/maintenance/policeassurance/{a.pk}/change/"})
    if peut("maintenance.view_visitetechnique"):
        for v in VisiteTechnique.objects.filter(date_prochaine__lte=dans30).order_by("vehicule", "-date_visite").distinct()[:10]:
            if VisiteTechnique.objects.filter(vehicule=v.vehicule, date_visite__gt=v.date_visite).exists():
                continue
            exp = v.date_prochaine < auj
            d["alertes"].append({"n": "urgent" if exp else "attention",
                                 "m": f"Visite technique {v.vehicule.immatriculation} {'dépassée' if exp else 'à faire avant'} le {v.date_prochaine:%d/%m/%Y}",
                                 "u": f"/admin/maintenance/visitetechnique/{v.pk}/change/"})
    if peut("maintenance.view_incident"):
        n = Incident.objects.exclude(statut__in=["resolu", "cloture"]).count()
        if n:
            d["alertes"].append({"n": "info", "m": f"{n} incident{'s' if n > 1 else ''} non résolu{'s' if n > 1 else ''}",
                                 "u": "/admin/maintenance/incident/"})
    ordre = {"urgent": 0, "attention": 1, "info": 2}
    d["alertes"].sort(key=lambda a: ordre[a["n"]])
    return d
