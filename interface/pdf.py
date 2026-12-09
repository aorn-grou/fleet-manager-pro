"""Export PDF des listes (rapport propre) et import de tableaux depuis un PDF (même analyse que l'Excel)."""
import io
import re
from pathlib import Path

from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.utils import timezone
from django.utils.html import strip_tags
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from core.models import JournalActivite

POLICES = Path(__file__).resolve().parent / "polices"
_ok = False


def _polices():
    global _ok
    if not _ok:
        pdfmetrics.registerFont(TTFont("FM", str(POLICES / "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont("FMB", str(POLICES / "DejaVuSans-Bold.ttf")))
        _ok = True


def _texte(html):
    t = strip_tags(str(html)).replace("&nbsp;", " ").replace(" ", " ").strip()
    return "—" if t in ("", "None") else t


@login_required
def exporter_pdf(request, cle):
    from .excel import _module
    from .outils import libelle_champ, valeur
    from .views import filtrer_liste

    _polices()
    module = _module(cle, request, "view")
    qs, q, filtres = filtrer_liste(request, module)
    total = qs.count()
    model = module.model
    cols = module.colonnes
    cel = ParagraphStyle("c", fontName="FM", fontSize=7.6, leading=9.4)
    tete = ParagraphStyle("t", fontName="FMB", fontSize=7.6, leading=9.4, textColor=colors.white)
    lignes = [[Paragraph(str(libelle_champ(model, c)), tete) for c in cols]]
    for obj in qs[:3000]:
        lignes.append([Paragraph(_texte(valeur(obj, c)).replace("&", "&amp;").replace("<", "&lt;"), cel) for c in cols])
    largeur = landscape(A4)[0] - 24 * mm
    t = Table(lignes, colWidths=[largeur / len(cols)] * len(cols), repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E3A8A")),
                           ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F1F5F9")]),
                           ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#CBD5E1")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    actifs = []
    for f in filtres:
        choisi = next((str(lib) for k, lib in f.get("choix", []) if str(k) == str(f.get("val"))), None)
        if choisi:
            actifs.append(f"{f.get('libelle', '')} : {choisi}")
    if q:
        actifs.insert(0, f"Recherche : « {q} »")
    titre = ParagraphStyle("h", fontName="FMB", fontSize=15, leading=19, textColor=colors.HexColor("#0F172A"))
    doux = ParagraphStyle("d", fontName="FM", fontSize=8.5, leading=11, textColor=colors.HexColor("#475569"))
    maintenant = timezone.localtime()
    E = [Paragraph(f"{module.titre}", titre),
         Paragraph(f"{total} élément{'s' if total > 1 else ''} · édité le {maintenant:%d/%m/%Y à %H:%M} par "
                   f"{request.user.get_full_name() or request.user.username}"
                   + (f" · {' · '.join(actifs)}" if actifs else ""), doux),
         Spacer(1, 6), t]
    if total > 3000:
        E.append(Paragraph("Liste limitée aux 3 000 premières lignes : utilisez les filtres ou l'export Excel.", doux))

    def decor(c, doc):
        c.saveState()
        c.setFont("FMB", 8.5); c.setFillColor(colors.HexColor("#1E3A8A"))
        c.drawString(12 * mm, landscape(A4)[1] - 8 * mm, "Fleet Manager Pro — Madagascar Medical Technology")
        c.setFont("FM", 7.5); c.setFillColor(colors.HexColor("#64748B"))
        c.drawRightString(landscape(A4)[0] - 12 * mm, 7 * mm, f"Page {doc.page}")
        c.drawString(12 * mm, 7 * mm, f"{module.titre} · {maintenant:%d/%m/%Y %H:%M}")
        c.restoreState()

    flux = io.BytesIO()
    SimpleDocTemplate(flux, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm, topMargin=13 * mm,
                      bottomMargin=12 * mm, title=str(module.titre)).build(E, onFirstPage=decor, onLaterPages=decor)
    JournalActivite.ecrire("exportation", None, request.user, module=module.cle, motif=f"Export PDF de {total} ligne(s)")
    r = HttpResponse(flux.getvalue(), content_type="application/pdf")
    r["Content-Disposition"] = f'attachment; filename="{module.cle}-{maintenant:%Y-%m-%d}.pdf"'
    return r


def pdf_vers_classeur(contenu):
    """Tableaux d'un PDF (texte, pas une photo scannée) → classeur Excel en mémoire, une feuille par tableau."""
    import pdfplumber
    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    with pdfplumber.open(io.BytesIO(contenu)) as pdf:
        for p, page in enumerate(pdf.pages[:60], 1):
            tableaux = page.extract_tables() or []
            if not tableaux:  # tableau sans traits : on tente l'alignement du texte
                tableaux = page.extract_tables({"vertical_strategy": "text", "horizontal_strategy": "text"}) or []
            avant = (page.extract_text() or "").splitlines()[:3]
            for t, tab in enumerate(tableaux, 1):
                lignes = [[(re.sub(r"\s+", " ", c).strip() if isinstance(c, str) else c) for c in l] for l in tab if l]
                if len(lignes) < 2 or max(len(l) for l in lignes) < 2:
                    continue
                ws = wb.create_sheet(f"Page {p} tableau {t}"[:31])
                for a in avant[:2]:  # titres au-dessus du tableau (ex. nom de la société)
                    if a.strip() and not any(a.strip() in str(c) for c in lignes[0]):
                        ws.append([a.strip()])
                for l in lignes:
                    ws.append(l)
    if not wb.worksheets:
        raise ValueError("aucun tableau lisible")
    flux = io.BytesIO()
    wb.save(flux)
    return flux.getvalue()
