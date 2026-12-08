"""
Assistant intelligent — réponses calculées par des règles déterministes à partir de la base.
Fonctionne sans service d'IA externe ; aucune donnée n'est envoyée hors du serveur.
Chaque réponse indique les données utilisées. Rien n'est inventé.
"""
from django.utils.timezone import localtime
from datetime import timedelta
from decimal import Decimal

from django.db.models import F, Sum
from django.utils import timezone

from .outils import ar


def _liste(items, vide):
    return items if items else [vide]


def vehicules_disponibles():
    from parc.models import Vehicule
    qs = Vehicule.objects.filter(statut="disponible").select_related("categorie")
    return ("Véhicules disponibles aujourd'hui",
            _liste([f"{v.immatriculation} — {v.marque} {v.modele} ({v.categorie}, {v.nb_places} places)" for v in qs],
                   "Aucun véhicule n'est disponible en ce moment."),
            "Statut actuel des véhicules", "/m/vehicules/?statut=disponible")


def chauffeurs_disponibles():
    from parc.models import Chauffeur
    maintenant = timezone.now()
    qs = Chauffeur.objects.filter(statut="disponible").exclude(
        indisponibilites__debut__lte=maintenant, indisponibilites__fin__gte=maintenant).prefetch_related("categories_permis")
    lignes = []
    for c in qs:
        permis = ", ".join(p.code for p in c.categories_permis.all()) or "permis non renseigné"
        alerte = "" if c.permis_valide else " ⚠ permis expiré"
        lignes.append(f"{c.nom} {c.prenom} — permis {permis}, {c.annees_experience} an(s) d'expérience{alerte}")
    return ("Chauffeurs disponibles", _liste(lignes, "Aucun chauffeur disponible actuellement."),
            "Statut des chauffeurs et indisponibilités en cours", "/m/chauffeurs/?statut=disponible")


def plus_gros_consommateur():
    from carburant.models import Ravitaillement
    debut = timezone.localdate() - timedelta(days=90)
    qs = (Ravitaillement.objects.filter(statut="valide", date__date__gte=debut).values("vehicule__immatriculation")
          .annotate(l=Sum("quantite_litres"), m=Sum("montant")).order_by("-l")[:5])
    return ("Véhicules qui consomment le plus (90 derniers jours)",
            _liste([f"{r['vehicule__immatriculation']} : {r['l']:.0f} L — {ar(r['m'])}" for r in qs],
                   "Aucun ravitaillement validé sur la période."),
            "Ravitaillements validés depuis le " + debut.strftime("%d/%m/%Y") + " (consommation brute, à rapprocher des kilomètres)",
            "/m/ravitaillements/")


def consommation_reelle():
    from parc.models import Vehicule
    qs = Vehicule.objects.filter(conso_moyenne__isnull=False).order_by("-conso_moyenne")
    lignes = []
    for v in qs:
        l = f"{v.immatriculation} ({v.marque} {v.modele}) : {v.conso_moyenne} L/100 km".replace(".", ",")
        if v.cout_km_carburant:
            l += f" — {ar(v.cout_km_carburant)} par km"
        if v.conso_theorique:
            l += f" (prévu {v.conso_theorique} L/100 km)".replace(".", ",")
        lignes.append(l)
    return ("Consommation réelle de chaque véhicule",
            _liste(lignes, "Pas encore assez de pleins : il faut au moins 2 ravitaillements validés par véhicule."),
            "Calculée automatiquement sur les 10 derniers pleins validés (litres et coûts ÷ kilomètres parcourus)",
            "/m/vehicules/")


def depenses_du_mois():
    from carburant.models import Ravitaillement
    from finances.models import Depense
    from maintenance.models import Entretien
    debut = timezone.localdate().replace(day=1)
    carbu = Ravitaillement.objects.filter(statut="valide", date__date__gte=debut).aggregate(s=Sum("montant"))["s"] or Decimal(0)
    entr = Entretien.objects.exclude(statut="annule").filter(date__gte=debut).aggregate(s=Sum("cout_total"))["s"] or Decimal(0)
    autres = (Depense.objects.filter(source="manuel", date__gte=debut)
              .exclude(categorie__nom__in=["Carburant", "Entretien", "Réparation"]).aggregate(s=Sum("montant"))["s"] or Decimal(0))
    return (f"Dépenses depuis le {debut:%d/%m/%Y}",
            [f"Carburant : {ar(carbu)}", f"Entretiens et réparations : {ar(entr)}", f"Autres frais : {ar(autres)}",
             f"Total : {ar(carbu + entr + autres)}"],
            "Ravitaillements validés, entretiens non annulés, dépenses saisies (sans double comptage des cartes)",
            "/m/depenses/")


def cartes_a_recharger():
    from carburant.models import CarteCarburant
    qs = CarteCarburant.objects.filter(statut="active", solde_actuel__lte=F("seuil_minimal"))
    return ("Cartes à recharger",
            _liste([f"{c.numero} ({c.vehicule.immatriculation if c.vehicule else 'sans véhicule'}) : {ar(c.solde_actuel)} pour un seuil de {ar(c.seuil_minimal)}" for c in qs],
                   "Aucune carte n'est sous son seuil minimal."),
            "Soldes calculés à partir des transactions enregistrées", "/m/rechargements/")


def entretiens_a_prevoir():
    from maintenance.models import PlanEntretien
    lignes = [f"{p.vehicule.immatriculation} : {p.type_entretien}" + (f" le {p.prochaine_date:%d/%m/%Y}" if p.prochaine_date else "")
              + (f" ou à {p.prochain_km:,} km".replace(",", " ") if p.prochain_km else "")
              for p in PlanEntretien.objects.filter(statut__in=["propose", "programme"]).select_related("vehicule", "type_entretien")[:15]]
    return ("Entretiens à prévoir", _liste(lignes, "Aucun entretien n'est planifié pour le moment."),
            "Planning des entretiens", "/m/planning-entretien/")


def assurances_expirantes():
    from maintenance.models import PoliceAssurance
    limite = timezone.localdate() + timedelta(days=30)
    qs = PoliceAssurance.objects.filter(date_expiration__lte=limite).select_related("vehicule").order_by("date_expiration")
    return ("Assurances qui expirent dans les 30 jours",
            _liste([f"{a.vehicule.immatriculation} — {a.compagnie} n° {a.numero_police} : {a.date_expiration:%d/%m/%Y}" for a in qs],
                   "Aucune assurance n'expire dans les 30 prochains jours."),
            "Polices d'assurance enregistrées", "/m/assurances/")


def non_factures():
    from deplacements.models import Deplacement
    qs = Deplacement.objects.filter(km_retour__isnull=False, lignes_facture__isnull=True).select_related("vehicule", "chauffeur")[:15]
    return ("Déplacements terminés pas encore facturés",
            _liste([f"{d.vehicule.immatriculation} — {localtime(d.depart_reel):%d/%m/%Y} — {d.distance_reelle} km — {ar(d.cout)}" for d in qs],
                   "Tous les déplacements terminés sont facturés."),
            "Déplacements avec kilométrage de retour et sans ligne de facture", "/m/factures/nouveau/")


def plus_couteux():
    from parc.models import Vehicule
    lignes = []
    for v in Vehicule.objects.exclude(statut="archive"):
        carbu = v.ravitaillements.filter(statut="valide").aggregate(s=Sum("montant"))["s"] or 0
        entr = v.entretiens.exclude(statut="annule").aggregate(s=Sum("cout_total"))["s"] or 0
        autres = v.depenses.filter(source="manuel").exclude(categorie__nom__in=["Carburant", "Entretien", "Réparation"]).aggregate(s=Sum("montant"))["s"] or 0
        total = carbu + entr + autres
        km = v.km_actuel - v.km_initial
        if total:
            lignes.append((total, f"{v.immatriculation} : {ar(total)}" + (f" — {ar(total / km)} par km" if km > 0 else "")))
    lignes.sort(reverse=True)
    return ("Véhicules les plus coûteux à exploiter", _liste([l for _, l in lignes[:5]], "Aucun coût enregistré pour le moment."),
            "Carburant validé + entretiens + autres dépenses, divisés par les kilomètres parcourus", "/m/vehicules/")


QUESTIONS = [
    ("vehicules", "Quels véhicules sont disponibles aujourd'hui ?", "car", vehicules_disponibles),
    ("chauffeurs", "Quels chauffeurs peuvent partir en mission ?", "id-card", chauffeurs_disponibles),
    ("conso", "Quel véhicule consomme le plus de carburant ?", "fuel", plus_gros_consommateur),
    ("conso-reelle", "Quelle est la consommation réelle de chaque véhicule ?", "gauge", consommation_reelle),
    ("depenses", "Combien avons-nous dépensé ce mois-ci ?", "banknote", depenses_du_mois),
    ("cartes", "Quelles cartes doivent être rechargées ?", "battery-low", cartes_a_recharger),
    ("entretiens", "Quels véhicules nécessitent un entretien ?", "wrench", entretiens_a_prevoir),
    ("assurances", "Quelles assurances arrivent à expiration ?", "shield-alert", assurances_expirantes),
    ("factures", "Quels déplacements n'ont pas encore été facturés ?", "receipt", non_factures),
    ("couts", "Quels véhicules coûtent le plus cher à exploiter ?", "trending-up", plus_couteux),
]
