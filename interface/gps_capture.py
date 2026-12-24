"""Kilométrage depuis une capture d'écran ou une photo du logiciel GPS.

La lecture de l'image (OCR) se fait dans le navigateur avec Tesseract.js : l'image n'est
jamais envoyée ni gardée sur le serveur, elle disparaît dès que la page est fermée.
Le serveur reçoit seulement le texte lu, retrouve les véhicules et les kilométrages,
contrôle leur cohérence, puis enregistre les relevés validés.
"""
import json
import re
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from deplacements.models import ReleveKilometrage
from parc.models import Vehicule

# Un nombre suivi d'une unité : 87148 km, 87 148 km, 87.148,5 km, 125000 m, 54000 mi
_NOMBRE = r"(\d{1,3}(?:[  .,’']\d{3})+|\d+)(?:[.,](\d{1,2}))?"
RE_KM = re.compile(_NOMBRE + r"\s*(km|kms|kilom[eè]tres?|mi|miles?|m)\b(?!\s*/\s*[hn])", re.I)  # pas les vitesses « km/h »
RE_ODO = re.compile(r"(odom[eèé]tre|odometer|kilom[eé]trage|compteur|mileage)\s*[:=]?\s*" + _NOMBRE, re.I)
SAUT_MAX_JOUR = 1200     # km par jour au-delà desquels on signale une incohérence
CONFUSIONS = str.maketrans({"O": "0", "D": "0", "Q": "0", "I": "1", "L": "1", "|": "1", "S": "5", "B": "8", "Z": "2"})


def _norm(texte):
    return re.sub(r"[^0-9A-Z]", "", texte.upper())


def _cles(v):
    """Façons dont l'immatriculation peut apparaître dans le texte lu (avec les erreurs classiques de lecture)."""
    imm = _norm(v.immatriculation)
    cles = {imm}
    m = re.match(r"(\d+)([A-Z]+)$", imm)
    if m:
        cles.add(m.group(2) + m.group(1))  # TBA1234
    return {c for c in cles if len(c) >= 4}


def _chiffres_ocr(ligne):
    """Corrige O→0, I→1… uniquement dans les groupes qui ressemblent à des nombres."""
    return re.sub(r"\b[0-9OoDQIl|SBZ]{3,}\b", lambda m: m.group(0).upper().translate(CONFUSIONS)
                  if sum(c.isdigit() for c in m.group(0)) >= len(m.group(0)) / 2 else m.group(0), ligne)


def _valeur(entier, decimales, unite):
    n = float(re.sub(r"\D", "", entier) + ("." + decimales if decimales else ""))
    unite = (unite or "km").lower()
    if unite.startswith("mi"):
        n *= 1.609344
    elif unite == "m":
        n /= 1000  # odomètre converti en kilomètres
    return int(round(n))


def kms_de(ligne):
    ligne = _chiffres_ocr(ligne)
    avec_unite = list(RE_KM.finditer(ligne))
    res = [_valeur(m.group(1), m.group(2), m.group(3)) for m in avec_unite]
    debuts = {m.start(1) for m in avec_unite}
    # « Odomètre 87148 » sans unité : on compte en km (sauf si le nombre a déjà son unité)
    res += [_valeur(m.group(2), m.group(3), "km") for m in RE_ODO.finditer(ligne) if m.start(2) not in debuts]
    return [k for k in res if k >= 10]


RE_LABEL_IMM = re.compile(r"immatricul\w*\W{0,3}([0-9A-Z][0-9A-Z \-]{4,14})", re.I)
RE_LABEL_ODO = re.compile(r"odom[eèé]tre|odometer|mileage", re.I)


def _fiche(lignes, vehicules):
    """Panneau « Donnée » d'un véhicule : « Immatriculation 6456TBN » … « Odomètre 87148 km »."""
    vehicule = None
    for l in lignes:
        for m in RE_LABEL_IMM.finditer(_chiffres_ocr(l)):
            n = _norm(m.group(1))
            vehicule = next((v for v in vehicules if any(n.startswith(c) or c in n for c in _cles(v))), vehicule)
    if not vehicule:
        return None, None
    for i, l in enumerate(lignes):
        if RE_LABEL_ODO.search(l):
            for j in range(i, min(i + 3, len(lignes))):
                kms = kms_de(lignes[j]) if j == i else kms_de(lignes[j])[:1]
                if kms:
                    return vehicule, max(kms)
    return vehicule, None


def analyser_texte(texte, vehicules=None):
    """Retourne [{vehicule, km, ligne}] : une entrée par véhicule trouvé (le plus grand km proche de son immatriculation)."""
    vehicules = list(vehicules if vehicules is not None else Vehicule.objects.exclude(statut="archive"))
    lignes = [l.strip() for l in (texte or "").splitlines() if l.strip()]
    normees = [_norm(_chiffres_ocr(l)) for l in lignes]
    trouves = {}
    v_fiche, km_fiche = _fiche(lignes, vehicules)
    for v in vehicules:
        cles = _cles(v)
        for i, n in enumerate(normees):
            if any(c in n or c in _norm(lignes[i]) for c in cles):
                # km sur la même ligne, sinon sur les 3 lignes suivantes (fiche détaillée)
                for j in range(i, min(i + 4, len(lignes))):
                    if j > i and any(any(c in normees[j] for c in _cles(w)) for w in vehicules if w.pk != v.pk):
                        break  # on arrive sur un autre véhicule
                    if j > i and v_fiche and RE_LABEL_ODO.search(lignes[j]):
                        break  # l'odomètre du panneau appartient au véhicule de la fiche
                    kms = kms_de(lignes[j])
                    if kms:
                        km = max(kms)
                        if v.pk not in trouves or km > trouves[v.pk]["km"]:
                            trouves[v.pk] = {"vehicule": v, "km": km, "ligne": lignes[j][:120]}
                        break
                else:
                    trouves.setdefault(v.pk, {"vehicule": v, "km": None, "ligne": lignes[i][:120]})
    if v_fiche and km_fiche:
        trouves[v_fiche.pk] = {"vehicule": v_fiche, "km": km_fiche, "ligne": f"Immatriculation {v_fiche.immatriculation} · Odomètre {km_fiche} km"}
    # Capture d'un seul véhicule : immatriculation en haut, « Odomètre 87148 km » plus bas
    sans_km = [t for t in trouves.values() if t["km"] is None]
    if len(trouves) == 1 and sans_km:
        kms = [k for l in lignes for k in kms_de(l)]
        odo = [k for l in lignes for k in (_valeur(m.group(2), m.group(3), "km") for m in RE_ODO.finditer(_chiffres_ocr(l)))]
        if odo or kms:
            sans_km[0]["km"] = max(odo or kms)
    avec_km = [t for t in trouves.values() if t["km"] is not None]
    return avec_km or list(trouves.values())[:1]  # les véhicules vus sans kilométrage ne sont pas listés


def controler(v, km, quand=None):
    """Message d'alerte si le kilométrage lu n'est pas cohérent, sinon ''."""
    quand = quand or timezone.now()
    if km is None:
        return "Kilométrage non lu : saisissez-le."
    if km < v.km_actuel:
        return f"Plus petit que le dernier kilométrage connu ({v.km_actuel} km)."
    dernier = v.releves_km.order_by("-date").first()
    if dernier and km > dernier.kilometrage:
        jours = max((quand - dernier.date).total_seconds() / 86400, 1)
        if (km - dernier.kilometrage) / jours > SAUT_MAX_JOUR:
            return f"+{km - dernier.kilometrage} km en {jours:.0f} jour(s) depuis le dernier relevé : vérifiez."
    return ""


def course_en_cours(v):
    from deplacements.models import Deplacement

    return (Deplacement.objects.filter(vehicule_id=v.pk, statut="en_cours").select_related("demande").order_by("-depart_reel").first()
            if getattr(v, "_state", None) else None)


def _ar(x):
    return f"{x:,.0f}".replace(",", " ")


def estimations(v, km):
    """Ce que le kilométrage lu entraîne : course à clôturer (montant à facturer) et carburant consommé estimé."""
    from decimal import Decimal

    infos = {}
    if km is None:
        return infos
    dep = course_en_cours(v)
    if dep and km >= dep.km_depart:
        distance = km - dep.km_depart
        montant = Decimal(distance) * (dep.tarif_km_applique or 0) + (dep.frais_supplementaires or 0)
        infos["course"] = {"pk": dep.pk, "numero": dep.demande.numero if dep.demande_id else f"DEP-{dep.pk}",
                           "trajet": dep.demande.trajet if dep.demande_id else "", "distance": distance,
                           "montant": float(montant), "texte": f"{distance} km × {_ar(dep.tarif_km_applique or 0)} Ar = {_ar(montant)} Ar"}
    parcourus = km - v.km_actuel
    if parcourus > 0:
        conso = getattr(v, "conso_moyenne", None) or getattr(v, "conso_theorique", None)
        litres = Decimal(parcourus) * Decimal(conso) / 100 if conso else None
        cout = None
        if getattr(v, "cout_km_carburant", None):
            cout = Decimal(parcourus) * v.cout_km_carburant
        elif litres is not None and getattr(v, "_state", None):
            from carburant.models import Ravitaillement

            prix = (Ravitaillement.objects.filter(vehicule_id=v.pk).exclude(statut="annule").order_by("-date")
                    .values_list("prix_litre", flat=True).first())
            cout = litres * prix if prix else None
        if litres is not None:
            infos["carburant"] = {"litres": float(round(litres, 1)), "ar": float(round(cout)) if cout is not None else None,
                                  "texte": f"≈ {litres:.1f} L".replace(".", ",") + (f" ≈ {_ar(cout)} Ar" if cout is not None else "")}
    return infos


def _lignes(resultats):
    out = []
    for r in resultats:
        v = r["vehicule"]
        alerte = controler(v, r["km"])
        out.append({"pk": v.pk, "immatriculation": v.immatriculation, "libelle": str(v), "km": r["km"],
                    "km_actuel": v.km_actuel, "parcourus": (r["km"] - v.km_actuel) if r["km"] is not None else None,
                    "alerte": alerte, "ligne": r["ligne"], **estimations(v, r["km"])})
    return out


def _droit(request):
    if not request.user.has_perm("parc.change_vehicule"):
        raise PermissionDenied


@login_required
def page(request):
    _droit(request)
    vehicules = Vehicule.objects.exclude(statut="archive").order_by("immatriculation")
    recents = ReleveKilometrage.objects.filter(source="gps").select_related("vehicule", "saisi_par")[:15]
    return render(request, "interface/gps_capture.html", {"vehicules": vehicules, "recents": recents})


def cloturer_course(request, dep, km, quand):
    """Enregistre le retour de la course avec l'odomètre GPS : distance, montant et facture se calculent tout seuls."""
    from django.core.exceptions import ValidationError

    from .views import _facture_auto

    dep.retour_reel, dep.km_retour = quand, km
    try:
        dep.full_clean()
        dep.save()
    except ValidationError as e:
        messages.error(request, f"Course {dep.demande.numero if dep.demande_id else dep.pk} non clôturée : " + " ".join(e.messages))
        return False
    messages.success(request, f"Course {dep.demande.numero if dep.demande_id else dep.pk} clôturée avec l'odomètre GPS : "
                              f"{dep.distance_reelle} km, {_ar(dep.cout)} Ar.")
    _facture_auto(request, dep)
    return True


@login_required
@require_POST
def analyser(request):
    _droit(request)
    try:
        texte = json.loads(request.body or b"{}").get("texte", "")
    except ValueError:
        texte = ""
    return JsonResponse({"lignes": _lignes(analyser_texte(texte[:200000]))})


@login_required
@require_POST
def enregistrer(request):
    _droit(request)
    pks = request.POST.getlist("vehicule")
    faits, refus = [], []
    maintenant = timezone.now()
    with transaction.atomic():
        for i, pk in enumerate(pks):
            if request.POST.get(f"garder_{i}") != "on":
                continue
            v = Vehicule.objects.select_for_update().filter(pk=pk).first() if str(pk).isdigit() else None
            km_txt = re.sub(r"\D", "", request.POST.get(f"km_{i}", ""))
            if not v or not km_txt:
                continue
            km = int(km_txt)
            alerte = controler(v, km, maintenant)
            force = request.POST.get(f"confirmer_{i}") == "on"
            if alerte and km < v.km_actuel and not force:
                refus.append(f"{v.immatriculation} : {alerte} Cochez « Je confirme » pour l'enregistrer quand même.")
                continue
            infos = estimations(v, km)
            ReleveKilometrage.objects.create(vehicule=v, date=maintenant, kilometrage=km, source="gps",
                                             reference="Capture GPS", incoherent=bool(alerte), saisi_par=request.user)
            texte = f"{v.immatriculation} = {km} km"
            if "carburant" in infos:
                texte += f" (carburant consommé {infos['carburant']['texte']})"
            dep = course_en_cours(v)
            if dep and request.POST.get(f"cloturer_{i}") == "on" and request.user.has_perm("deplacements.change_deplacement"):
                cloturer_course(request, dep, km, maintenant)  # met aussi à jour le kilométrage du véhicule
                v.refresh_from_db()
            if km > v.km_actuel:
                v.km_actuel = km
                v.save(update_fields=["km_actuel", "modifie_le"])
            faits.append(texte)
    if faits:
        messages.success(request, f"{len(faits)} kilométrage(s) enregistré(s) : " + ", ".join(faits) + ". L'image n'a pas été gardée.")
    for r in refus:
        messages.error(request, r)
    if not faits and not refus:
        messages.info(request, "Aucune ligne cochée : rien n'a été enregistré.")
    return redirect("gps_capture")
