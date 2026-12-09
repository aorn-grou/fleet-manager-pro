"""Export d'une fiche (ex. une réparation mécanique en détail) en Excel ou en PDF, prêt à imprimer ou à envoyer."""
import io

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.html import strip_tags
from django.contrib.auth.decorators import login_required
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from core.models import JournalActivite


def _texte(v):
    return " ".join(strip_tags(str(v if v is not None else "")).replace("\xa0", " ").split()) or "—"


def _contenu(request, cle, pk):
    from .outils import libelle_champ, valeur
    from .views import _champs_affiches, _module
    from django.apps import apps

    module = _module(cle, request)
    obj = get_object_or_404(module.model, pk=pk)
    champs = [(str(l), _texte(v)) for l, v in _champs_affiches(obj)]
    tableaux = []
    for modele, fk, cols in module.lignes:
        L = apps.get_model(modele)
        objets = list(L.objects.filter(**{fk: obj}))
        if not objets:
            continue
        avec_montant = hasattr(L, "montant")
        tableaux.append({
            "titre": str(L._meta.verbose_name_plural).capitalize(),
            "entetes": [str(libelle_champ(L, c)) for c in cols] + (["Montant"] if avec_montant else []),
            "rangs": [[_texte(valeur(o, c)) for c in cols] + ([_texte(valeur(o, "montant"))] if avec_montant else []) for o in objets],
        })
    return module, obj, champs, tableaux


def _nom_fichier(obj, ext):
    t = str(obj)
    for car in '<>:"/\\|?*':
        t = t.replace(car, " ")
    return f"{' '.join(t.split())[:80]}.{ext}"


@login_required
def fiche_excel(request, cle, pk):
    module, obj, champs, tableaux = _contenu(request, cle, pk)
    wb = Workbook()
    ws = wb.active
    ws.title = str(module.titre)[:31].replace("/", " ")
    trait = Side(style="thin", color="94A3B8")
    cadre = Border(left=trait, right=trait, top=trait, bottom=trait)
    bleu = PatternFill("solid", fgColor="1E3A8A")
    gris = PatternFill("solid", fgColor="EEF2FF")
    ws.column_dimensions["A"].width = 32
    ws.column_dimensions["B"].width = 70
    ws.merge_cells("A1:B1")
    ws["A1"] = str(obj)
    ws["A1"].font = Font(bold=True, size=15, color="FFFFFF")
    ws["A1"].fill = bleu
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 30
    maintenant = timezone.localtime()
    ws.merge_cells("A2:B2")
    ws["A2"] = f"{module.titre} · édité le {maintenant:%d/%m/%Y à %H:%M} par {request.user.get_full_name() or request.user.username}"
    ws["A2"].font = Font(italic=True, size=9, color="475569")
    l = 3
    for lib, val in champs:
        l += 1
        a, b = ws.cell(row=l, column=1, value=lib), ws.cell(row=l, column=2, value=val)
        a.font = Font(bold=True)
        a.fill = gris
        for c in (a, b):
            c.border = cadre
            c.alignment = Alignment(vertical="top", wrap_text=True)
    for t in tableaux:
        l += 2
        ws.cell(row=l, column=1, value=t["titre"]).font = Font(bold=True, size=12, color="1E3A8A")
        l += 1
        for i, e in enumerate(t["entetes"], 1):
            c = ws.cell(row=l, column=i, value=e)
            c.font, c.fill, c.border = Font(bold=True, color="FFFFFF"), bleu, cadre
        for rang in t["rangs"]:
            l += 1
            for i, v in enumerate(rang, 1):
                c = ws.cell(row=l, column=i, value=v)
                c.border = cadre
                c.alignment = Alignment(vertical="top", wrap_text=True)
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    flux = io.BytesIO()
    wb.save(flux)
    JournalActivite.ecrire("exportation", obj, request.user, module=module.cle, motif="Fiche exportée en Excel")
    r = HttpResponse(flux.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    r["Content-Disposition"] = f'attachment; filename="{_nom_fichier(obj, "xlsx")}"'
    return r


@login_required
def fiche_pdf(request, cle, pk):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from .pdf import _polices

    _polices()
    module, obj, champs, tableaux = _contenu(request, cle, pk)
    esc = lambda t: t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    cel = ParagraphStyle("c", fontName="FM", fontSize=9.5, leading=12.5)
    lib = ParagraphStyle("l", fontName="FMB", fontSize=9.5, leading=12.5, textColor=colors.HexColor("#1E3A8A"))
    tete = ParagraphStyle("t", fontName="FMB", fontSize=8.5, leading=11, textColor=colors.white)
    petit = ParagraphStyle("p", fontName="FM", fontSize=8.5, leading=11)
    titre = ParagraphStyle("h", fontName="FMB", fontSize=16, leading=20, textColor=colors.HexColor("#0F172A"))
    sous = ParagraphStyle("s", fontName="FMB", fontSize=12, leading=16, textColor=colors.HexColor("#1E3A8A"), spaceBefore=10)
    doux = ParagraphStyle("d", fontName="FM", fontSize=8.5, leading=11, textColor=colors.HexColor("#475569"))
    largeur = A4[0] - 30 * mm
    maintenant = timezone.localtime()
    E = [Paragraph(esc(str(obj)), titre),
         Paragraph(f"{esc(str(module.titre))} · édité le {maintenant:%d/%m/%Y à %H:%M} par "
                   f"{esc(request.user.get_full_name() or request.user.username)}", doux), Spacer(1, 8)]
    t = Table([[Paragraph(esc(l), lib), Paragraph(esc(v), cel)] for l, v in champs], colWidths=[largeur * 0.32, largeur * 0.68])
    t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                           ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#EEF2FF")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    E.append(t)
    for tb in tableaux:
        E.append(Paragraph(esc(tb["titre"]), sous))
        n = len(tb["entetes"])
        tt = Table([[Paragraph(esc(e), tete) for e in tb["entetes"]]] + [[Paragraph(esc(v), petit) for v in r] for r in tb["rangs"]],
                   colWidths=[largeur / n] * n, repeatRows=1)
        tt.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E3A8A")),
                                ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#CBD5E1")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        E.append(tt)
    E += [Spacer(1, 28), Table([[Paragraph("Visa du responsable :", lib), Paragraph("Visa du prestataire / chauffeur :", lib)]],
                               colWidths=[largeur / 2] * 2, rowHeights=[46])]

    def decor(c, doc):
        c.saveState()
        c.setFont("FMB", 8.5)
        c.setFillColor(colors.HexColor("#1E3A8A"))
        c.drawString(15 * mm, A4[1] - 9 * mm, "Fleet Manager Pro — Madagascar Medical Technology")
        c.setFont("FM", 7.5)
        c.setFillColor(colors.HexColor("#64748B"))
        c.drawRightString(A4[0] - 15 * mm, 8 * mm, f"Page {doc.page}")
        c.drawString(15 * mm, 8 * mm, f"{module.titre} · {maintenant:%d/%m/%Y %H:%M}")
        c.restoreState()

    flux = io.BytesIO()
    SimpleDocTemplate(flux, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=15 * mm, bottomMargin=14 * mm,
                      title=str(obj)).build(E, onFirstPage=decor, onLaterPages=decor)
    JournalActivite.ecrire("exportation", obj, request.user, module=module.cle, motif="Fiche exportée en PDF")
    r = HttpResponse(flux.getvalue(), content_type="application/pdf")
    r["Content-Disposition"] = f'attachment; filename="{_nom_fichier(obj, "pdf")}"'
    return r
