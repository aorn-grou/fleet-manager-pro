"""
État carburant mensuel (modèle du client « CARBURANT CARTE TOTAL IMM DECEMBRE 2026 »).

Pour chaque société et chaque fournisseur (TOTAL, JOVENA…) :
  1. le solde restant de chaque carte à la date choisie, avec le total ;
  2. le nombre de prises de carburant du mois et le montant de rechargement, avec le total ;
  3. la phrase du chèque, avec le montant écrit en lettres (calculé, donc toujours juste).
Le fichier Excel garde de vraies formules (SOMME) et la mise en page du client, prête à imprimer.
"""
import datetime as dt
import io
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from core.models import JournalActivite, Parametre

from .lettres import en_lettres

MOIS = ["JANVIER", "FEVRIER", "MARS", "AVRIL", "MAI", "JUIN", "JUILLET", "AOUT", "SEPTEMBRE", "OCTOBRE", "NOVEMBRE", "DECEMBRE"]
ORDRES_DEFAUT = {"TOTAL": "TotalEnergies Marketing Madagasikara SA"}
CLE_ORDRES = "etat_carburant_ordres_cheque"

FOND_TITRE = PatternFill("solid", fgColor="ACB9CA")
FOND_DATE = PatternFill("solid", fgColor="00B0F0")
FOND_SOLDE = PatternFill("solid", fgColor="C6E0B4")
FOND_RECH = PatternFill("solid", fgColor="FFC000")
FOND_TOTAL = PatternFill("solid", fgColor="FF0000")
FOND_CHEQUE = PatternFill("solid", fgColor="F8CBAD")
TRAIT = Side(style="thin", color="000000")
CADRE = Border(left=TRAIT, right=TRAIT, top=TRAIT, bottom=TRAIT)
FORMAT_AR = '#,##0.00 "Ar"'


def _lignes_carte(c):
    """(IMMATRICULATION, VEHICULE) comme dans le fichier du client."""
    if c.vehicule_id:
        v = c.vehicule
        imm = v.immatriculation
        # Carte partagée par deux véhicules : le porteur peut écrire « 8755 TAM/5681 TBM »
        if c.porteur and c.porteur.replace(" ", "").upper().startswith(imm.replace(" ", "").upper()):
            imm = c.porteur.strip()
        return imm, (v.modele or v.marque or "").upper()
    porteur = (c.porteur or "").strip()
    if "moto" in porteur.lower():
        return "", porteur.upper()
    return porteur, ""


def _ordre(c):
    """Cartes avec véhicule d'abord (par immatriculation), puis motos, puis personnes."""
    imm, veh = _lignes_carte(c)
    return (0 if c.vehicule_id else 1 if not imm else 2, imm or veh)


def solde_a_date(carte, jour):
    fin = timezone.make_aware(dt.datetime.combine(jour, dt.time(23, 59, 59)))
    t = carte.transactions.filter(date__lte=fin).order_by("-date", "-pk").first()
    if t:
        return t.solde_apres
    if carte.cree_le and timezone.localdate(carte.cree_le) > jour:
        return Decimal(0)
    return carte.solde_initial


def groupes(jour, annee, mois, societes=None):
    """Liste des états : un par (société, fournisseur), avec leurs lignes calculées."""
    from carburant.models import CarteCarburant

    debut = timezone.make_aware(dt.datetime(annee, mois, 1))
    fin = timezone.make_aware(dt.datetime(annee + (mois == 12), mois % 12 + 1, 1))
    qs = (CarteCarburant.objects.exclude(statut="archivee").select_related("societe", "vehicule")
          .annotate(prises=Count("ravitaillements", filter=Q(ravitaillements__statut="valide",
                                                            ravitaillements__date__gte=debut, ravitaillements__date__lt=fin))))
    if societes:
        qs = qs.filter(societe_id__in=societes)
    res = {}
    for c in qs:
        four = (c.fournisseur or "").strip().upper() or "CARBURANT"
        cle = (c.societe.sigle if c.societe_id else "SANS SOCIÉTÉ", four)
        imm, veh = _lignes_carte(c)
        res.setdefault(cle, []).append({"carte": c, "imm": imm, "veh": veh, "solde": solde_a_date(c, jour),
                                        "prises": c.prises, "recharge": c.montant_recharge_habituel})
    etats = []
    for (sigle, four), lignes in sorted(res.items()):
        lignes.sort(key=lambda l: _ordre(l["carte"]))
        etats.append({"sigle": sigle, "fournisseur": four, "lignes": lignes,
                      "titre": f"CARBURANT CARTE {four} {sigle}  {MOIS[mois - 1]} {annee}"})
    return etats


def ordres_cheque():
    o = dict(ORDRES_DEFAUT)
    o.update(Parametre.get(CLE_ORDRES, {}) or {})
    return o


def _cellule(ws, ref, valeur=None, gras=False, taille=11, fond=None, align="left", cadre=True, fmt=None):
    c = ws[ref]
    if valeur is not None:
        c.value = valeur
    c.font = Font(name="Calibri", bold=gras, size=taille)
    c.alignment = Alignment(horizontal=align, vertical="center", wrap_text=True)
    if fond:
        c.fill = fond
    if cadre:
        c.border = CADRE
    if fmt:
        c.number_format = fmt
    return c


def remplir_feuille(ws, etat, jour, ordre, etabli_par):
    for col, larg in zip("ABCD", (26, 30, 26, 26)):
        ws.column_dimensions[col].width = larg
    ws.merge_cells("A1:D1")
    _cellule(ws, "A1", etat["titre"], gras=True, taille=18, fond=FOND_TITRE, align="center")
    ws.merge_cells("A2:D2")
    _cellule(ws, "A2", jour.strftime("%d/%m/%Y"), gras=True, taille=16, fond=FOND_DATE, align="center")
    ws.row_dimensions[1].height = 34
    ws.row_dimensions[2].height = 26
    for col in "BCD":
        ws[f"{col}1"].border = ws[f"{col}2"].border = CADRE
    # 1. Soldes restants
    r = 3
    for col, titre in zip("ABCD", ("IMMATRICULATION", "VEHICULE", "MONTANT", None)):
        _cellule(ws, f"{col}{r}", titre, gras=True, fond=FOND_SOLDE if titre else None, align="center")
    debut = r + 1
    for l in etat["lignes"]:
        r += 1
        _cellule(ws, f"A{r}", l["imm"])
        _cellule(ws, f"B{r}", l["veh"])
        _cellule(ws, f"C{r}", float(l["solde"]), align="right", fmt=FORMAT_AR)
        _cellule(ws, f"D{r}", None)
    r += 1
    _cellule(ws, f"A{r}", None)
    _cellule(ws, f"B{r}", "TOTAL", gras=True, fond=FOND_TOTAL)
    _cellule(ws, f"C{r}", f"=SUM(C{debut}:C{r - 1})" if etat["lignes"] else 0, gras=True, taille=12, align="right", fmt=FORMAT_AR)
    _cellule(ws, f"D{r}", None)
    # 2. Rechargements
    r += 1
    for col, titre in zip("ABCD", ("IMMATRICULATION", "VEHICULE", "Nbre de Prise carburant", "MONTANT TOTAL")):
        _cellule(ws, f"{col}{r}", titre, gras=True, fond=FOND_RECH, align="center")
    debut = r + 1
    for l in etat["lignes"]:
        r += 1
        _cellule(ws, f"A{r}", l["imm"])
        _cellule(ws, f"B{r}", l["veh"])
        _cellule(ws, f"C{r}", l["prises"] or None, align="center")
        _cellule(ws, f"D{r}", float(l["recharge"]), align="right", fmt=FORMAT_AR)
    r += 1
    _cellule(ws, f"A{r}", None)
    _cellule(ws, f"B{r}", "TOTAL", gras=True, taille=14, fond=FOND_TOTAL)
    _cellule(ws, f"C{r}", f"=SUM(C{debut}:C{r - 1})" if etat["lignes"] else 0, gras=True, align="center")
    _cellule(ws, f"D{r}", f"=SUM(D{debut}:D{r - 1})" if etat["lignes"] else 0, gras=True, taille=14, align="right", fmt=FORMAT_AR)
    ws.row_dimensions[r].height = 24
    # 3. Chèque (montant en lettres calculé par le logiciel)
    total = sum((l["recharge"] for l in etat["lignes"]), Decimal(0))
    r += 1
    ws.merge_cells(f"A{r}:D{r + 1}")
    phrase = (f"Chèque pour chargement au nom de \"{ordre}\" Arrêté à la somme de "
              f"\"{en_lettres(int(total)).upper()} ARIARY\"")
    _cellule(ws, f"A{r}", phrase, gras=True, taille=12, fond=FOND_CHEQUE, align="center")
    for rr in (r, r + 1):
        ws.row_dimensions[rr].height = 30
        for col in "ABCD":
            ws[f"{col}{rr}"].border = CADRE
    r += 4
    ws.merge_cells(f"C{r}:D{r}")
    _cellule(ws, f"C{r}", f"Etablie par l'intermédiaire : {etabli_par}".rstrip(" :") + ("" if etabli_par else " :"),
             align="center", cadre=False)
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.orientation = "portrait"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_options.horizontalCentered = True
    return total


def _decimal(v, defaut):
    try:
        return Decimal(str(v).replace(" ", "").replace(" ", "").replace("\xa0", "").replace(",", ".")) if str(v).strip() else defaut
    except InvalidOperation:
        return defaut


@login_required
def etat_carburant(request):
    if not request.user.has_perm("carburant.view_cartecarburant"):
        raise PermissionDenied
    from core.models import Societe

    aujourd = timezone.localdate()
    src = request.POST if request.method == "POST" else request.GET
    try:
        jour = dt.date.fromisoformat(src.get("jour", "")) if src.get("jour") else aujourd
    except ValueError:
        jour = aujourd
    try:
        annee, mois = (int(x) for x in src.get("mois", "").split("-")) if src.get("mois") else (jour.year, jour.month)
        dt.date(annee, mois, 1)
    except ValueError:
        annee, mois = jour.year, jour.month
    choisies = [int(x) for x in src.getlist("societes") if x.isdigit()]
    etats = groupes(jour, annee, mois, choisies or None)
    ordres = ordres_cheque()
    etabli_par = src.get("etabli_par", "").strip()

    if request.method == "POST":
        # Montants de rechargement modifiés à l'écran, et ordre du chèque par fournisseur
        for e in etats:
            e["ordre"] = request.POST.get(f"ordre_{e['fournisseur']}", "").strip() or ordres.get(e["fournisseur"], e["fournisseur"])
            for l in e["lignes"]:
                l["recharge"] = _decimal(request.POST.get(f"recharge_{l['carte'].pk}", ""), l["recharge"])
        nouveaux = {e["fournisseur"]: e["ordre"] for e in etats}
        if any(ordres.get(k) != v for k, v in nouveaux.items()):
            p, _ = Parametre.objects.get_or_create(cle=CLE_ORDRES, defaults={"valeur": {}, "description": "Ordre des chèques de l'état carburant"})
            p.valeur = {**(p.valeur or {}), **nouveaux}
            p.save()
        if request.POST.get("retenir"):
            for e in etats:
                for l in e["lignes"]:
                    if l["recharge"] != l["carte"].montant_recharge_habituel:
                        type(l["carte"]).objects.filter(pk=l["carte"].pk).update(montant_recharge_habituel=l["recharge"])
        if not etats:
            messages.error(request, "Aucune carte carburant pour ces sociétés : ajoutez d'abord les cartes.")
        else:
            wb = Workbook()
            wb.remove(wb.active)
            for e in etats:
                nom = f"{e['fournisseur']} {e['sigle']}"[:31]
                for car in "[]:*?/\\":
                    nom = nom.replace(car, " ")
                remplir_feuille(wb.create_sheet(nom), e, jour, e["ordre"], etabli_par)
            flux = io.BytesIO()
            wb.save(flux)
            JournalActivite.ecrire("exportation", None, request.user, module="cartes",
                                   motif=f"État carburant {mois:02d}/{annee} ({len(etats)} feuille(s))")
            rep = HttpResponse(flux.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            rep["Content-Disposition"] = f'attachment; filename="Etat carburant {MOIS[mois - 1].capitalize()} {annee}.xlsx"'
            return rep

    for e in etats:
        e["ordre"] = ordres.get(e["fournisseur"], e["fournisseur"])
        e["total_solde"] = sum((l["solde"] for l in e["lignes"]), Decimal(0))
        e["total_recharge"] = sum((l["recharge"] for l in e["lignes"]), Decimal(0))
        e["total_prises"] = sum(l["prises"] for l in e["lignes"])
        e["lettres"] = en_lettres(int(e["total_recharge"])).upper() + " ARIARY"
    return render(request, "interface/etat_carburant.html", {
        "titre": "État carburant du mois", "etats": etats, "jour": jour, "mois_val": f"{annee}-{mois:02d}",
        "libelle_mois": f"{MOIS[mois - 1].capitalize()} {annee}", "societes": Societe.objects.all(), "choisies": choisies,
        "etabli_par": etabli_par,
    })
