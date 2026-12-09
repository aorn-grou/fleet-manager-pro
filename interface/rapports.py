"""
« Dossier du parc » : le classeur Excel du client (PASSATION) regénéré automatiquement depuis le logiciel.

Feuilles, dans l'ordre du fichier du client :
  VEHICULE ET ETAT · CHAUFFEUR ET COURSIER · COURSES CONSORTIUM · ETAT CARBURANT · CARTES ·
  une feuille par assureur (ex. SANLAM) · COLLABORATEURS
+ la fiche de suivi d'un véhicule (SUIVI CARBURANT et SUIVI ENTRETIEN), depuis la fiche du véhicule.
Les codes secrets des cartes ne sont jamais exportés (ils ne sont pas enregistrés dans le logiciel).
"""
import datetime as dt
import io
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Avg, Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from core.models import JournalActivite

from .etat_carburant import MOIS, solde_a_date

TRAIT = Side(style="thin", color="000000")
CADRE = Border(left=TRAIT, right=TRAIT, top=TRAIT, bottom=TRAIT)
FOND_ENTETE = PatternFill("solid", fgColor="D9E1F2")
FOND_GROUPE = PatternFill("solid", fgColor="F2F2F2")
FOND_TITRE = PatternFill("solid", fgColor="ACB9CA")
FOND_TOTAL = PatternFill("solid", fgColor="FFF2CC")
FORMAT_AR = '#,##0 "Ar"'
FEUILLES = [
    ("vehicules", "VEHICULE ET ETAT", "Véhicules, chauffeurs, état, entretien à prévoir, prestataire"),
    ("chauffeurs", "CHAUFFEUR ET COURSIER", "Chauffeurs, coursiers et mécaniciens par société"),
    ("courses", "COURSES CONSORTIUM", "Courses du mois : quotidiennes, planifiées, urgences"),
    ("carburant", "ETAT CARBURANT", "Consommation moyenne, solde, prises et rechargement par carte"),
    ("cartes", "CARTES", "Cartes carburant par société (sans les codes secrets)"),
    ("assurances", "ASSURANCES", "Une feuille par assureur : dates de renouvellement"),
    ("collaborateurs", "COLLABORATEURS", "Prestataires et collaborateurs avec leurs contacts"),
]


def _c(ws, ligne, col, valeur=None, gras=False, fond=None, align="left", fmt=None, taille=11, cadre=True):
    c = ws.cell(row=ligne, column=col, value=valeur)
    c.font = Font(name="Calibri", bold=gras, size=taille)
    c.alignment = Alignment(horizontal=align, vertical="center", wrap_text=True)
    if fond:
        c.fill = fond
    if cadre:
        c.border = CADRE
    if fmt:
        c.number_format = fmt
    return c


def _entete(ws, ligne, titres, largeurs=None):
    for i, t in enumerate(titres, 1):
        _c(ws, ligne, i, t, gras=True, fond=FOND_ENTETE, align="center")
    if largeurs:
        for i, w in enumerate(largeurs, 1):
            ws.column_dimensions[get_column_letter(i)].width = w
    ws.row_dimensions[ligne].height = 44 if any(len(str(t or "")) > 18 for t in titres) else 30


def _titre(ws, ligne, texte, nb_col, fond=FOND_TITRE, taille=14):
    ws.merge_cells(start_row=ligne, start_column=1, end_row=ligne, end_column=nb_col)
    _c(ws, ligne, 1, texte, gras=True, fond=fond, align="center", taille=taille)
    for col in range(2, nb_col + 1):
        ws.cell(row=ligne, column=col).border = CADRE
    ws.row_dimensions[ligne].height = 24


def _fusion_groupe(ws, col, debut, fin):
    if fin > debut:
        ws.merge_cells(start_row=debut, start_column=col, end_row=fin, end_column=col)
    ws.cell(row=debut, column=col).alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)


def _impression(ws, paysage=True):
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.orientation = "landscape" if paysage else "portrait"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.freeze_panes = ws.freeze_panes or None


def est_moto(v):
    return bool(v and v.categorie_id and "moto" in v.categorie.nom.lower())


def _sigle(obj):
    return obj.societe.sigle if getattr(obj, "societe_id", None) else "SANS SOCIÉTÉ"


def _nom_vehicule(v):
    return (v.modele or v.marque or "").upper()


# ---------------------------------------------------------------- VEHICULE ET ETAT
def feuille_vehicules(ws):
    from maintenance.models import Entretien, PlanEntretien
    from parc.models import Vehicule

    _entete(ws, 1, ["Véhicule à la charge de", "Véhicules", "Immatriculation", "Dédié à", "Chauffeurs", "Etat du véhicule",
                    "Entretien à prévoir", "Fournisseur et prestataire", "NOTE"], [18, 22, 16, 18, 34, 18, 46, 30, 16])
    ws.freeze_panes = "A2"
    vs = (Vehicule.objects.exclude(statut="archive")
          .select_related("societe", "categorie", "departement", "chauffeur_principal", "chauffeur_remplacant"))
    vs = sorted(vs, key=lambda v: (_sigle(v), est_moto(v), v.immatriculation))
    ouverts = {}
    for e in Entretien.objects.filter(statut__in=["programme", "en_cours"]).select_related("type_entretien").order_by("date"):
        ouverts.setdefault(e.vehicule_id, []).append(e)
    plans = {}
    for p in PlanEntretien.objects.filter(statut__in=["propose", "programme"]).select_related("type_entretien"):
        plans.setdefault(p.vehicule_id, []).append(p)
    l, groupe, debut = 1, None, 2
    etats = {"immobilise": "HS", "en_reparation": "En réparation", "en_deplacement": "En déplacement", "reserve": "Réservé"}
    for v in vs:
        l += 1
        s = _sigle(v)
        if s != groupe:
            if groupe is not None:
                _fusion_groupe(ws, 1, debut, l - 1)
            groupe, debut = s, l
            _c(ws, l, 1, s, gras=True)
        else:
            _c(ws, l, 1)
        chauffeurs = " / ".join(str(c.nom).upper() for c in (v.chauffeur_principal, v.chauffeur_remplacant) if c)
        travaux = [((e.description or "").strip() or e.type_entretien.nom) for e in ouverts.get(v.pk, [])]
        travaux += [f"{p.type_entretien.nom}" + (f" (le {p.prochaine_date:%d/%m/%Y})" if p.prochaine_date else "")
                    + (f" (à {p.prochain_km} km)" if p.prochain_km else "") for p in plans.get(v.pk, [])]
        garages = list(dict.fromkeys(e.garage for e in ouverts.get(v.pk, []) if e.garage))
        if not garages:
            dernier = v.entretiens.exclude(garage="").order_by("-date").first()
            garages = [dernier.garage] if dernier else []
        note = "MOTO" if est_moto(v) else ""
        if v.observations:
            note = (note + " — " if note else "") + v.observations.strip().splitlines()[0][:60]
        valeurs = [_nom_vehicule(v), v.immatriculation, (v.departement.nom.upper() if v.departement_id else ""),
                   chauffeurs, etats.get(v.statut, ""), " + ".join(travaux), " / ".join(garages), note]
        for i, val in enumerate(valeurs, 2):
            _c(ws, l, i, val, gras=(i in (2, 6) and bool(val)))
    if groupe is not None:
        _fusion_groupe(ws, 1, debut, l)
    motos = sum(1 for v in vs if est_moto(v))
    l += 3
    for lib, val in [("TOTAL VEHICULES :", len(vs) - motos), ("TOTAL MOTOS :", motos), ("TOTAL", len(vs)),
                     ("TOTAL VEHICULES HS:", sum(1 for v in vs if v.statut == "immobilise"))]:
        _c(ws, l, 1, lib, gras=True, fond=FOND_TOTAL)
        _c(ws, l, 2, val, gras=True, align="center")
        l += 1
    _impression(ws)


# ---------------------------------------------------------------- CHAUFFEUR ET COURSIER
def _role(fonction):
    f = (fonction or "").lower()
    return "mecanicien" if "mécan" in f or "mecan" in f else "coursier" if "coursier" in f else "chauffeur"


def feuille_chauffeurs(ws):
    from parc.models import Chauffeur

    _entete(ws, 1, ["SOCIETE", "NOM", "CONTACT", "FONCTION"], [22, 30, 20, 38])
    ws.freeze_panes = "A2"
    cs = sorted(Chauffeur.objects.exclude(statut="archive").select_related("societe"),
                key=lambda c: (_sigle(c), {"chauffeur": 0, "coursier": 1, "mecanicien": 2}[_role(c.fonction)], c.nom))
    l, groupe, debut = 1, None, 2
    for c in cs:
        l += 1
        cle = (_sigle(c), _role(c.fonction) == "mecanicien")
        if cle != groupe:
            if groupe is not None:
                _fusion_groupe(ws, 1, debut, l - 1)
            groupe, debut = cle, l
            _c(ws, l, 1, ("Mécanicien " if cle[1] else "Chauffeur ") + cle[0], gras=True)
        else:
            _c(ws, l, 1)
        _c(ws, l, 2, f"{c.nom} {c.prenom}".strip().upper())
        _c(ws, l, 3, c.telephone)
        _c(ws, l, 4, c.fonction)
    if groupe is not None:
        _fusion_groupe(ws, 1, debut, l)
    l += 2
    roles = [_role(c.fonction) for c in cs]
    for lib, cle in [("TOTAL CHAUFFEURS:", "chauffeur"), ("TOTAL MECANICIENS:", "mecanicien"), ("TOTAL COURSIERS:", "coursier")]:
        _c(ws, l, 1, lib, gras=True, fond=FOND_TOTAL)
        _c(ws, l, 2, roles.count(cle), gras=True, align="center")
        l += 1
    _impression(ws, paysage=False)


# ---------------------------------------------------------------- COURSES CONSORTIUM
def feuille_courses(ws, annee, mois):
    from deplacements.models import DemandeDeplacement

    debut = timezone.make_aware(dt.datetime(annee, mois, 1))
    fin = timezone.make_aware(dt.datetime(annee + (mois == 12), mois % 12 + 1, 1))
    _titre(ws, 1, f"COURSES DU MOIS DE {MOIS[mois - 1]} {annee}", 6)
    for i, t in enumerate(["COURSE QUOTIDIENNE", "COURSE PLANIFIÉE", "URGENCE"]):
        ws.merge_cells(start_row=2, start_column=2 * i + 1, end_row=2, end_column=2 * i + 2)
        _c(ws, 2, 2 * i + 1, t, gras=True, fond=FOND_ENTETE, align="center")
        ws.cell(row=2, column=2 * i + 2).border = CADRE
        _c(ws, 3, 2 * i + 1, "COURSE", gras=True, fond=FOND_ENTETE, align="center")
        _c(ws, 3, 2 * i + 2, "SERVICE ET DEMANDEUR", gras=True, fond=FOND_ENTETE, align="center")
    for col, w in zip("ABCDEF", (40, 26, 40, 26, 40, 26)):
        ws.column_dimensions[col].width = w
    colonnes = {"quotidienne": 1, "planifiee": 3, "urgence": 5}
    listes = {k: [] for k in colonnes}
    qs = (DemandeDeplacement.objects.filter(depart_prevu__gte=debut, depart_prevu__lt=fin).exclude(statut="annulee")
          .select_related("departement", "societe", "demandeur").order_by("depart_prevu"))
    for d in qs:
        motif = (d.motif or "").strip().splitlines()[0][:80] if d.motif else ""
        course = f"{motif} ({d.destination})" if motif and d.destination.lower() not in motif.lower() else (motif or d.destination)
        service = " / ".join(x for x in [d.departement.nom.upper() if d.departement_id else "",
                                         d.societe.sigle if d.societe_id else "",
                                         (d.demandeur.get_full_name() or d.demandeur.username) if d.demandeur_id else ""] if x)
        couple = (course, service)
        if couple not in listes[d.type_course]:
            listes[d.type_course].append(couple)
    for type_c, col in colonnes.items():
        for i, (course, service) in enumerate(listes[type_c]):
            _c(ws, 4 + i, col, course)
            _c(ws, 4 + i, col + 1, service)
    hauteur = max([len(x) for x in listes.values()] + [0])
    for i in range(hauteur):
        for col in range(1, 7):
            ws.cell(row=4 + i, column=col).border = CADRE
    if not hauteur:
        ws.merge_cells("A4:F4")
        _c(ws, 4, 1, "Aucune course enregistrée ce mois-ci.", align="center")
    _impression(ws)


# ---------------------------------------------------------------- ETAT CARBURANT (modèle complet du client)
def feuille_carburant(ws, jour, annee, mois):
    from carburant.models import CarteCarburant

    debut = timezone.make_aware(dt.datetime(annee, mois, 1))
    fin = timezone.make_aware(dt.datetime(annee + (mois == 12), mois % 12 + 1, 1))
    trois_mois = debut - dt.timedelta(days=92)
    cartes = (CarteCarburant.objects.exclude(statut="archivee").select_related("societe", "vehicule", "vehicule__departement")
              .annotate(prises=Count("ravitaillements", filter=Q(ravitaillements__statut="valide", ravitaillements__date__gte=debut,
                                                                ravitaillements__date__lt=fin)),
                        moyenne=Avg("ravitaillements__montant", filter=Q(ravitaillements__statut="valide",
                                                                        ravitaillements__date__gte=trois_mois))))
    groupes = {}
    for c in cartes:
        groupes.setdefault((_sigle(c), (c.fournisseur or "").strip().upper() or "CARBURANT"), []).append(c)
    titres = ["IMMATRICULATION", "VEHICULE", "Numéro immatriculation carte", "Consommation moyenne",
              f"Solde restante du {jour:%d/%m/%y}", "Nbre de Prise carburant", "Montant de rechargement", "NOTE"]
    for i, w in enumerate((20, 26, 18, 16, 18, 14, 18, 16), 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    l = 1
    if not groupes:
        _c(ws, 1, 1, "Aucune carte carburant enregistrée.", cadre=False)
    for (sigle, four), liste in sorted(groupes.items()):
        _titre(ws, l, f"CARBURANT {four} {sigle}" if four != "CARBURANT" else f"CARBURANT {sigle}", 8)
        l += 1
        _entete(ws, l, titres)
        premier = l + 1
        liste.sort(key=lambda c: (0 if c.vehicule_id else 1, c.vehicule.immatriculation if c.vehicule_id else c.porteur))
        for c in liste:
            l += 1
            v = c.vehicule
            imm = v.immatriculation if v else ""
            if v and c.porteur and c.porteur.replace(" ", "").upper().startswith(imm.replace(" ", "").upper()):
                imm = c.porteur.strip()
            note = "DIRECTION" if v and v.departement_id and "direction" in v.departement.nom.lower() else ""
            if c.observations:
                note = (note + " — " if note else "") + c.observations.strip().splitlines()[0][:40]
            valeurs = [imm, _nom_vehicule(v) if v else (c.porteur or "").upper(), c.numero,
                       float(round(c.moyenne)) if c.moyenne else None, float(solde_a_date(c, jour)),
                       c.prises, float(c.montant_recharge_habituel), note]
            for i, val in enumerate(valeurs, 1):
                _c(ws, l, i, val, align="right" if i in (4, 5, 7) else "center" if i == 6 else "left",
                   fmt=FORMAT_AR if i in (4, 5, 7) else None)
        l += 1
        for i in range(1, 9):
            _c(ws, l, i)
        _c(ws, l, 5, "TOTAL", gras=True, fond=FOND_TOTAL, align="center")
        _c(ws, l, 6, f"=SUM(F{premier}:F{l - 1})", gras=True, align="center")
        _c(ws, l, 7, f"=SUM(G{premier}:G{l - 1})", gras=True, align="right", fmt=FORMAT_AR)
        l += 3
    _impression(ws)


# ---------------------------------------------------------------- CARTES (sans code)
def feuille_cartes(ws):
    from carburant.models import CarteCarburant

    l = 1
    cartes = sorted(CarteCarburant.objects.exclude(statut="archivee").select_related("societe", "vehicule"),
                    key=lambda c: (_sigle(c), c.numero))
    for col, w in zip("ABCDE", (18, 22, 24, 22, 16)):
        ws.column_dimensions[col].width = w
    groupe = None
    for c in cartes:
        s = _sigle(c)
        if s != groupe:
            if groupe is not None:
                l += 1
            groupe = s
            _titre(ws, l, s, 5)
            l += 1
            _entete(ws, l, ["Numéro carte", "Immatriculation", "Porteur", "Marque", "Fournisseur"])
        l += 1
        v = c.vehicule
        for i, val in enumerate([c.numero, v.immatriculation if v else "", c.porteur or s,
                                 f"{v.marque} {v.modele}".strip().upper() if v else "", (c.fournisseur or "").upper()], 1):
            _c(ws, l, i, val)
    l += 2
    _c(ws, l, 1, "Les codes secrets des cartes ne sont pas enregistrés dans le logiciel (sécurité).", cadre=False)
    _impression(ws, paysage=False)


# ---------------------------------------------------------------- ASSURANCES (une feuille par assureur)
def feuilles_assurances(wb):
    from maintenance.models import PoliceAssurance
    from parc.models import Vehicule

    dernieres = {}
    for p in PoliceAssurance.objects.select_related("vehicule", "vehicule__societe", "vehicule__categorie").order_by("date_expiration"):
        dernieres[p.vehicule_id] = p
    par_compagnie = {}
    for p in dernieres.values():
        if p.vehicule.statut != "archive":
            par_compagnie.setdefault(p.compagnie.strip().upper(), []).append(p)
    sans = [v for v in Vehicule.objects.exclude(statut="archive").select_related("societe") if v.pk not in dernieres]
    for compagnie, polices in sorted(par_compagnie.items()) or [("ASSURANCES", [])]:
        ws = wb.create_sheet(_nom_feuille(compagnie))
        _entete(ws, 1, ["Société", "Véhicules", "Immatriculation", "Date de renouvellement assurance", "NOTE"], [16, 26, 18, 22, 22])
        ws.freeze_panes = "A2"
        l, groupe, debut = 1, None, 2
        for p in sorted(polices, key=lambda p: (_sigle(p.vehicule), p.vehicule.immatriculation)):
            l += 1
            v = p.vehicule
            s = _sigle(v)
            if s != groupe:
                if groupe is not None:
                    _fusion_groupe(ws, 1, debut, l - 1)
                groupe, debut = s, l
                _c(ws, l, 1, s, gras=True)
            else:
                _c(ws, l, 1)
            expire = p.date_expiration < timezone.localdate()
            note = "HS" if v.statut == "immobilise" else ""
            if expire:
                note = (note + " — " if note else "") + "EXPIRÉE"
            _c(ws, l, 2, _nom_vehicule(v))
            _c(ws, l, 3, v.immatriculation)
            _c(ws, l, 4, p.date_expiration, align="center", fmt="DD/MM/YYYY")
            _c(ws, l, 5, note, gras=expire)
        if groupe is not None:
            _fusion_groupe(ws, 1, debut, l)
        _impression(ws, paysage=False)
    if sans:
        ws = wb.create_sheet("SANS ASSURANCE")
        _entete(ws, 1, ["Société", "Véhicules", "Immatriculation", "NOTE"], [16, 26, 18, 30])
        for i, v in enumerate(sorted(sans, key=lambda v: (_sigle(v), v.immatriculation)), 2):
            for j, val in enumerate([_sigle(v), _nom_vehicule(v), v.immatriculation, "Aucune assurance enregistrée"], 1):
                _c(ws, i, j, val)
        _impression(ws, paysage=False)


# ---------------------------------------------------------------- COLLABORATEURS
def feuille_collaborateurs(ws):
    from core.models import Prestataire

    _titre(ws, 1, "LISTE DES PRESTATAIRES ET COLLABORATEURS", 5)
    _entete(ws, 2, ["N°", "Nom du prestataire", "Type de prestation", "Nom et contact", "Lieu"], [6, 28, 26, 60, 32])
    l = 2
    for n, p in enumerate(Prestataire.objects.order_by("-actif", "nom"), 1):
        contacts = [x.strip() for x in (p.contacts or "").splitlines() if x.strip()]
        contacts += [x for x in [p.telephone, p.email, p.site_web] if x and not any(x in c for c in contacts)]
        contacts = contacts or [""]
        debut = l + 1
        for i, contact in enumerate(contacts):
            l += 1
            _c(ws, l, 1, n if i == 0 else None, align="center", gras=True)
            _c(ws, l, 2, p.nom.upper() if i == 0 else None, gras=True)
            _c(ws, l, 3, p.get_type_prestation_display().upper() if i == 0 else None)
            _c(ws, l, 4, contact)
            _c(ws, l, 5, p.lieu if i == 0 else None)
        for col in (1, 2, 3, 5):
            _fusion_groupe(ws, col, debut, l)
    _impression(ws)


# ---------------------------------------------------------------- Fiche de suivi d'un véhicule
def fiche_suivi(wb, v):
    ws = wb.create_sheet(_nom_feuille(f"SUIVI {v.immatriculation}"))
    for col, w in zip("ABCDEFGHI", (16, 18, 18, 18, 16, 18, 30, 16, 22)):
        ws.column_dimensions[col].width = w
    _titre(ws, 1, f"SUIVI CARBURANT — {_nom_vehicule(v)} {v.immatriculation}", 7)
    ws.merge_cells("B2:D2")
    for col, t in zip("ABEFG", ["DATE", "MOUVEMENT", "QUANTITE EN LITRE", "SOLDE RESTANTE", "COMMENTAIRE"]):
        _c(ws, 2, " ABCDEFG".index(col), t, gras=True, fond=FOND_ENTETE, align="center")
    for col, t in zip((2, 3, 4), ["Montant rechargé", "Solde actuel", "Montant débité"]):
        _c(ws, 3, col, t, gras=True, fond=FOND_ENTETE, align="center")
    for col in (1, 5, 6, 7):
        ws.merge_cells(start_row=2, start_column=col, end_row=3, end_column=col)
        ws.cell(row=3, column=col).border = CADRE
    from carburant.models import TransactionCarte

    litres = {r.transaction_id: r.quantite_litres for r in v.ravitaillements.filter(transaction__isnull=False)}
    l = 3
    for t in TransactionCarte.objects.filter(Q(vehicule=v) | Q(carte__vehicule=v)).select_related("carte").order_by("date", "pk"):
        l += 1
        _c(ws, l, 1, timezone.localtime(t.date).date(), align="center", fmt="DD/MM/YYYY")
        _c(ws, l, 2, float(t.montant) if t.sens > 0 else None, align="right", fmt=FORMAT_AR)
        _c(ws, l, 3, float(t.solde_avant), align="right", fmt=FORMAT_AR)
        _c(ws, l, 4, float(t.montant) if t.sens < 0 else None, align="right", fmt=FORMAT_AR)
        _c(ws, l, 5, float(litres[t.pk]) if t.pk in litres else None, align="center")
        _c(ws, l, 6, float(t.solde_apres), align="right", fmt=FORMAT_AR)
        _c(ws, l, 7, f"{t.get_type_operation_display()} — carte {t.carte.numero}" + (f" — {t.observations}" if t.observations else ""))
    if l == 3:
        l += 1
        ws.merge_cells(start_row=l, start_column=1, end_row=l, end_column=7)
        _c(ws, l, 1, "Aucun mouvement de carte pour ce véhicule.", align="center")
    l += 3
    _titre(ws, l, "SUIVI ENTRETIEN", 9)
    l += 1
    _c(ws, l, 1, "Fiche d'entretien de voiture", gras=True, cadre=False)
    l += 2
    entretiens = list(v.entretiens.exclude(statut="annule").select_related("type_entretien").order_by("date"))
    total = sum((e.cout_total for e in entretiens), Decimal(0))
    infos = [("Société propriétaire", _sigle(v)), ("Modèle voiture", f"{v.marque} {v.modele}".strip()),
             ("Année", v.annee_circulation or ""), ("Immatriculation", v.immatriculation), ("Moteur", v.type_carburant.nom)]
    for i, (lib, val) in enumerate(infos):
        _c(ws, l + i, 2, lib, gras=True)
        ws.merge_cells(start_row=l + i, start_column=3, end_row=l + i, end_column=5)
        _c(ws, l + i, 3, val)
    _c(ws, l + 3, 8, "Montant Total", gras=True, fond=FOND_TOTAL, align="center")
    l += len(infos) + 2
    _entete(ws, l, ["Date du service", "Kilométrage effectué", "Travail et/ou service effectué", "Date d'envoi",
                    "Date de réception", "Achat pièces", "Mécanicien", "Prix en Ar", "Notes"])
    premier = l + 1
    for e in entretiens:
        l += 1
        travail = e.type_entretien.nom + (f" — {e.description.strip()}" if e.description.strip() else "")
        valeurs = [e.date, e.kilometrage, travail, e.date_entree, e.sortie_reelle or e.sortie_prevue,
                   e.pieces_remplacees or (float(e.cout_pieces) if e.cout_pieces else None), e.garage,
                   float(e.cout_total), e.observations or e.get_statut_display()]
        for i, val in enumerate(valeurs, 1):
            _c(ws, l, i, val, align="center" if i in (1, 2, 4, 5) else "right" if i == 8 else "left",
               fmt="DD/MM/YYYY" if i in (1, 4, 5) else FORMAT_AR if i == 8 else None)
    _c(ws, premier - len(infos) + 1, 8, f"=SUM(H{premier}:H{l})" if entretiens else float(total), gras=True, align="center", fmt=FORMAT_AR)
    _impression(ws)
    return ws


def _nom_feuille(t):
    for car in "[]:*?/\\":
        t = t.replace(car, " ")
    return t.strip()[:31] or "Feuille"


def _reponse(wb, nom):
    flux = io.BytesIO()
    wb.save(flux)
    r = HttpResponse(flux.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    r["Content-Disposition"] = f'attachment; filename="{nom}"'
    return r


def construire(choix, jour, annee, mois):
    wb = Workbook()
    wb.remove(wb.active)
    noms = dict((k, n) for k, n, _ in FEUILLES)
    if "vehicules" in choix:
        feuille_vehicules(wb.create_sheet(noms["vehicules"]))
    if "chauffeurs" in choix:
        feuille_chauffeurs(wb.create_sheet(noms["chauffeurs"]))
    if "courses" in choix:
        feuille_courses(wb.create_sheet(noms["courses"]), annee, mois)
    if "carburant" in choix:
        feuille_carburant(wb.create_sheet(noms["carburant"]), jour, annee, mois)
    if "cartes" in choix:
        feuille_cartes(wb.create_sheet(noms["cartes"]))
    if "assurances" in choix:
        feuilles_assurances(wb)
    if "collaborateurs" in choix:
        feuille_collaborateurs(wb.create_sheet(noms["collaborateurs"]))
    if not wb.worksheets:
        wb.create_sheet("Vide")
    return wb


@login_required
def dossier_parc(request):
    if not request.user.has_perm("parc.view_vehicule"):
        raise PermissionDenied
    aujourd = timezone.localdate()
    src = request.POST if request.method == "POST" else request.GET
    try:
        jour = dt.date.fromisoformat(src.get("jour")) if src.get("jour") else aujourd
        annee, mois = (int(x) for x in src.get("mois").split("-")) if src.get("mois") else (jour.year, jour.month)
        dt.date(annee, mois, 1)
    except (ValueError, AttributeError):
        jour, annee, mois = aujourd, aujourd.year, aujourd.month
    if request.method == "POST":
        choix = request.POST.getlist("feuilles") or [k for k, _, _ in FEUILLES]
        wb = construire(choix, jour, annee, mois)
        JournalActivite.ecrire("exportation", None, request.user, module="vehicules",
                               motif=f"Dossier du parc Excel ({len(wb.worksheets)} feuille(s))")
        return _reponse(wb, f"Dossier parc {MOIS[mois - 1].capitalize()} {annee}.xlsx")
    return render(request, "interface/dossier_parc.html", {
        "titre": "Dossier du parc (Excel)", "feuilles": FEUILLES, "jour": jour, "mois_val": f"{annee}-{mois:02d}"})


@login_required
def fiche_suivi_vehicule(request, pk):
    from parc.models import Vehicule

    if not request.user.has_perm("parc.view_vehicule"):
        raise PermissionDenied
    v = get_object_or_404(Vehicule, pk=pk)
    wb = Workbook()
    wb.remove(wb.active)
    fiche_suivi(wb, v)
    JournalActivite.ecrire("exportation", None, request.user, module="vehicules", motif=f"Fiche de suivi {v.immatriculation}")
    return _reponse(wb, f"Fiche de suivi {v.immatriculation}.xlsx")
