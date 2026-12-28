"""Données du tableau de bord : uniquement calculées à partir de la base."""
from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Count, F, Sum
from django.utils import timezone

from .outils import ar

MOIS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
COUL_STATUT = {"disponible": "#10B981", "reserve": "#6366F1", "en_deplacement": "#06B6D4",
               "en_reparation": "#F59E0B", "immobilise": "#EF4444"}


def _mois_precedents(n):
    auj = timezone.localdate().replace(day=1)
    res = []
    for i in range(n - 1, -1, -1):
        y, m = auj.year, auj.month - i
        while m <= 0:
            m += 12
            y -= 1
        res.append(date(y, m, 1))
    return res


def _fin(d):
    return date(d.year + (d.month == 12), d.month % 12 + 1, 1)


def _solde_caisse():
    from finances.models import MouvementCaisse
    return MouvementCaisse.solde()


def donnees(user):
    from carburant.models import CarteCarburant, Ravitaillement
    from core.models import JournalActivite
    from deplacements.models import DemandeDeplacement, Deplacement
    from finances.models import Depense, Facture
    from maintenance.models import Entretien, Incident, PoliceAssurance, VisiteTechnique
    from parc.models import Chauffeur, Vehicule

    auj = timezone.localdate()
    dans30 = auj + timedelta(days=30)
    debut_mois = auj.replace(day=1)
    mois_prec = (debut_mois - timedelta(days=1)).replace(day=1)

    vehicules = Vehicule.objects.exclude(statut="archive")
    chauffeurs = Chauffeur.objects.exclude(statut="archive")
    cartes = CarteCarburant.objects.filter(statut="active")
    rav_valides = Ravitaillement.objects.filter(statut="valide")

    nb_v = vehicules.count()
    par_statut = dict(vehicules.values_list("statut").annotate(n=Count("id")))
    carbu_mois = rav_valides.filter(date__date__gte=debut_mois).aggregate(s=Sum("montant"))["s"] or Decimal(0)
    carbu_prec = rav_valides.filter(date__date__gte=mois_prec, date__date__lt=debut_mois).aggregate(s=Sum("montant"))["s"] or Decimal(0)
    km_mois = Deplacement.objects.filter(depart_reel__date__gte=debut_mois).aggregate(s=Sum("distance_reelle"))["s"] or 0
    impayees = Facture.objects.filter(statut__in=["non_payee", "partielle"])
    reste = sum((f.total - f.montant_paye for f in impayees), Decimal(0))
    bas = cartes.filter(solde_actuel__lte=F("seuil_minimal"))
    attente = DemandeDeplacement.objects.filter(statut="en_attente").count()

    def tendance(a, b):
        if not b:
            return None
        return round(float((a - b) / b * 100))

    kpi = [
        {"t": "Véhicules", "v": nb_v, "d": f"{par_statut.get('disponible', 0)} disponibles", "i": "car", "c": "bleu", "u": "/m/vehicules/"},
        {"t": "En déplacement", "v": par_statut.get("en_deplacement", 0), "d": f"{par_statut.get('reserve', 0)} réservés", "i": "navigation", "c": "cyan", "u": "/m/en-cours/"},
        {"t": "Chauffeurs", "v": chauffeurs.count(), "d": f"{chauffeurs.filter(statut='disponible').count()} disponibles", "i": "id-card", "c": "indigo", "u": "/m/chauffeurs/"},
        {"t": "Demandes en attente", "v": attente, "d": "à valider", "i": "clipboard-list", "c": "orange", "u": "/m/demandes/?statut=en_attente"},
        {"t": "Carburant ce mois", "v": ar(carbu_mois), "d": "vs mois dernier" if carbu_prec else "ravitaillements validés", "i": "fuel", "c": "vert", "u": "/m/ravitaillements/", "tendance": tendance(carbu_mois, carbu_prec)},
        {"t": "Solde des cartes", "v": ar(cartes.aggregate(s=Sum("solde_actuel"))["s"]), "d": f"{bas.count()} sous le seuil", "i": "credit-card", "c": "cyan", "u": "/m/cartes/"},
        {"t": "Kilomètres ce mois", "v": f"{km_mois:,}".replace(",", " "), "d": "distance réelle parcourue", "i": "route", "c": "indigo", "u": "/m/deplacements/"},
        {"t": "Factures impayées", "v": impayees.count(), "d": f"{ar(reste)} à encaisser", "i": "receipt", "c": "rouge", "u": "/m/factures/?statut=non_payee"},
    ]

    # Graphique : dépenses des 6 derniers mois (sans double comptage)
    mois = _mois_precedents(6)
    g_carbu, g_entretien, g_autres = [], [], []
    for d in mois:
        f = _fin(d)
        g_carbu.append(float(rav_valides.filter(date__date__gte=d, date__date__lt=f).aggregate(s=Sum("montant"))["s"] or 0))
        g_entretien.append(float(Entretien.objects.exclude(statut="annule").filter(date__gte=d, date__lt=f).aggregate(s=Sum("cout_total"))["s"] or 0))
        g_autres.append(float(Depense.objects.filter(source="manuel", date__gte=d, date__lt=f).exclude(
            categorie__nom__in=["Carburant", "Entretien", "Réparation"]).aggregate(s=Sum("montant"))["s"] or 0))
    depenses = {"labels": [f"{MOIS[d.month - 1]} {str(d.year)[2:]}" for d in mois],
                "carburant": g_carbu, "entretien": g_entretien, "autres": g_autres}

    statuts = [{"l": lib, "n": par_statut.get(code, 0), "c": COUL_STATUT[code]}
               for code, lib in Vehicule.STATUTS if code in COUL_STATUT and par_statut.get(code)]

    conso = list(rav_valides.filter(date__date__gte=auj - timedelta(days=30)).values("vehicule__immatriculation")
                 .annotate(l=Sum("quantite_litres")).order_by("-l")[:8])
    conso = {"labels": [c["vehicule__immatriculation"] for c in conso], "valeurs": [float(c["l"]) for c in conso]}
    soldes = {"labels": [c.numero for c in cartes.order_by("solde_actuel")[:8]],
              "valeurs": [float(c.solde_actuel) for c in cartes.order_by("solde_actuel")[:8]],
              "seuils": [float(c.seuil_minimal) for c in cartes.order_by("solde_actuel")[:8]]}

    # Alertes et échéances
    alertes = []
    for a in PoliceAssurance.objects.filter(date_expiration__lte=dans30).exclude(
            pk__in=PoliceAssurance.objects.filter(renouvelle__isnull=False).values("renouvelle")).select_related("vehicule")[:8]:
        exp = a.date_expiration < auj
        alertes.append(("urgent" if exp else "attention", "shield-alert", f"Assurance {a.vehicule.immatriculation}",
                        f"{'Expirée' if exp else 'Expire'} le {a.date_expiration:%d/%m/%Y}", f"/m/assurances/{a.pk}/"))
    vus = set()
    for v in VisiteTechnique.objects.order_by("vehicule_id", "-date_visite").select_related("vehicule"):
        if v.vehicule_id in vus:
            continue
        vus.add(v.vehicule_id)
        if v.date_prochaine <= dans30:
            exp = v.date_prochaine < auj
            alertes.append(("urgent" if exp else "attention", "clipboard-x", f"Visite technique {v.vehicule.immatriculation}",
                            f"{'Dépassée depuis' if exp else 'À faire avant'} le {v.date_prochaine:%d/%m/%Y}", f"/m/visites/{v.pk}/"))
    for c in chauffeurs.filter(date_expiration_permis__isnull=False, date_expiration_permis__lte=dans30)[:8]:
        exp = c.date_expiration_permis < auj
        alertes.append(("urgent" if exp else "attention", "id-card", f"Permis de {c.nom} {c.prenom}",
                        f"{'Expiré' if exp else 'Expire'} le {c.date_expiration_permis:%d/%m/%Y}", f"/m/chauffeurs/{c.pk}/"))
    from core.models import Parametre
    from parc.models import Vehicule as _V

    tol = Decimal(Parametre.get("surconsommation_tolerance_pct", 25))
    suivis = _V.objects.filter(conso_moyenne__isnull=False).exclude(statut="archive")
    for v in suivis.filter(conso_theorique__isnull=False):
        if v.conso_moyenne > v.conso_theorique * (1 + tol / 100):
            alertes.append(("attention", "gauge", f"Consommation élevée : {v.immatriculation}",
                            f"{v.conso_moyenne} L/100 km pour {v.conso_theorique} prévus".replace(".", ","), f"/m/vehicules/{v.pk}/"))
    for c in bas[:8]:
        alertes.append(("attention", "battery-low", f"{c} sous le seuil", f"Solde {ar(c.solde_actuel)} / seuil {ar(c.seuil_minimal)}", f"/m/cartes/{c.pk}/"))
    from carburant.models import DemandeRechargement, Ravitaillement as _Rav

    n_rec = DemandeRechargement.objects.filter(statut="en_attente").count()
    if n_rec:
        alertes.append(("urgent", "battery-charging", f"{n_rec} recharge{'s' if n_rec > 1 else ''} de carte à valider",
                        "L'argent ne sort de la caisse qu'après validation", "/m/rechargements/?statut=en_attente"))
    n_dem = DemandeDeplacement.objects.filter(statut="en_attente").count()
    if n_dem:
        alertes.append(("attention", "clipboard-check", f"{n_dem} demande{'s' if n_dem > 1 else ''} de déplacement à valider",
                        "Demandes des employés en attente de l'administrateur", "/m/demandes/?statut=en_attente"))
    n_sans_ticket = _Rav.objects.filter(justificatif="").exclude(statut="annule").filter(date__date__gte=debut_mois).count()
    if n_sans_ticket:
        alertes.append(("info", "camera-off", f"{n_sans_ticket} plein{'s' if n_sans_ticket > 1 else ''} sans photo du ticket",
                        "Ce mois-ci : ajoutez la photo pour garder une preuve", "/m/ravitaillements/"))
    from core.photos import occupation
    from .planning import manques_du_jour

    o = occupation()
    if o["alerte"]:
        alertes.append(("urgent", "siren", f"Photos : {o['pct']} % de la place utilisée",
                        f"{o['total_mo']} Mo sur {o['limite_mo']} Mo : exportez puis libérez la place", "/photos/"))
    manques = manques_du_jour(timezone.localdate())
    if manques:
        alertes.append(("urgent", "user-x", f"{len(manques)} véhicule(s) sans chauffeur aujourd'hui",
                        "Titulaire malade ou absent, pas de remplaçant : " + ", ".join(v.immatriculation for v in manques[:4]),
                        "/planning-chauffeurs/"))
    n_inc = Incident.objects.exclude(statut__in=["resolu", "cloture"]).count()
    if n_inc:
        alertes.append(("info", "triangle-alert", f"{n_inc} incident{'s' if n_inc > 1 else ''} non résolu{'s' if n_inc > 1 else ''}", "Suivi à assurer", "/m/incidents/"))
    alertes.sort(key=lambda a: {"urgent": 0, "attention": 1, "info": 2}[a[0]])

    # Résumé intelligent (phrases construites à partir des chiffres réels)
    phrases = []
    if nb_v:
        phrases.append(f"{par_statut.get('disponible', 0)} véhicule{'s' if par_statut.get('disponible', 0) > 1 else ''} sur {nb_v} "
                       f"{'sont disponibles' if par_statut.get('disponible', 0) > 1 else 'est disponible'}.")
    if bas.count():
        phrases.append(f"{bas.count()} carte{'s' if bas.count() > 1 else ''} carburant {'ont' if bas.count() > 1 else 'a'} atteint le seuil minimal.")
    t = tendance(carbu_mois, carbu_prec)
    if t is not None:
        phrases.append(f"Les dépenses de carburant ont {'augmenté' if t >= 0 else 'baissé'} de {abs(t)} % par rapport au mois précédent.")
    if suivis.exists():
        moy = sum(v.conso_moyenne for v in suivis) / suivis.count()
        phrases.append(f"Consommation moyenne réelle du parc : {moy:.1f} L/100 km sur {suivis.count()} véhicule"
                       f"{'s' if suivis.count() > 1 else ''} suivi{'s' if suivis.count() > 1 else ''}.".replace(".", ",", 1))
    urgentes = sum(1 for a in alertes if a[0] == "urgent")
    if urgentes:
        phrases.append(f"{urgentes} échéance{'s' if urgentes > 1 else ''} administrative{'s' if urgentes > 1 else ''} {'sont dépassées' if urgentes > 1 else 'est dépassée'}.")
    if attente:
        phrases.append(f"{attente} demande{'s' if attente > 1 else ''} de déplacement {'attendent' if attente > 1 else 'attend'} une validation.")
    if impayees.count():
        phrases.append(f"{ar(reste)} restent à encaisser sur {impayees.count()} facture{'s' if impayees.count() > 1 else ''}.")

    activite = JournalActivite.objects.select_related("utilisateur").exclude(module="authentification")[:7]

    demarrage = [
        ("Renseigner l'entreprise (nom, logo, NIF)", "/parametres/", bool(_entreprise_complete())),
        ("Configurer les types de véhicule et tarifs", "/m/categories-vehicule/", _existe("parc.CategorieVehicule")),
        ("Ajouter un premier véhicule", "/m/vehicules/nouveau/", nb_v > 0),
        ("Ajouter un premier chauffeur", "/m/chauffeurs/nouveau/", chauffeurs.exists()),
        ("Enregistrer une carte carburant", "/m/cartes/nouveau/", CarteCarburant.objects.exists()),
        ("Créer les comptes de l'équipe", "/utilisateurs/", _plusieurs_utilisateurs()),
    ]
    facturation = None
    if user.has_perm("finances.view_facture"):
        actives = Facture.objects.exclude(statut="annulee")
        brouillons = actives.filter(statut="brouillon")
        factures_mois = actives.exclude(statut="brouillon").filter(date__gte=debut_mois)
        facturation = {
            "brouillons": brouillons.count(), "montant_brouillons": ar(brouillons.aggregate(s=Sum("total"))["s"] or 0),
            "impayees": impayees.count(), "reste": ar(reste),
            "mois": ar(factures_mois.aggregate(s=Sum("total"))["s"] or 0), "nb_mois": factures_mois.count(),
            "caisse": ar(_solde_caisse()),
            "dernieres": list(actives.select_related("societe_emettrice", "societe_cliente", "client", "demande")
                              .order_by("-modifie_le")[:6]),
        }
        if brouillons.exists():
            alertes.insert(0, ("orange", "receipt", f"{brouillons.count()} facture{'s' if brouillons.count() > 1 else ''} à valider",
                               "Préparées automatiquement : vérifiez puis « Valider et numéroter »", "/m/factures/?statut=brouillon"))
    return {"kpi": kpi, "facturation": facturation, "depenses": depenses, "statuts": statuts, "conso": conso, "soldes": soldes,
            "alertes": alertes[:10], "resume": phrases, "activite": activite,
            "demarrage": demarrage, "demarrage_fait": sum(1 for d in demarrage if d[2]),
            "a_des_donnees": nb_v > 0}


def _existe(m):
    from django.apps import apps
    return apps.get_model(m).objects.exists()


def _entreprise_complete():
    from core.models import Entreprise
    e = Entreprise.objects.filter(pk=1).first()
    return e and (e.adresse or e.telephone or e.nif)


def _plusieurs_utilisateurs():
    from django.contrib.auth import get_user_model
    return get_user_model().objects.filter(is_active=True).count() > 1
