"""
Encaissement des factures et caisse.

- « Encaisser » (ou « Valider et encaisser » pour un brouillon) : en un seul écran, la facture est validée
  si besoin, puis le paiement est enregistré.
- « Caisse » : journal unique des entrées (paiements de factures) et des sorties (dépenses), avec le solde
  qui se calcule tout seul. On peut afficher tout, seulement les entrées ou seulement les sorties.
"""
import datetime as dt
import io
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from core.models import JournalActivite

ZERO = Decimal(0)


def factures_a_encaisser():
    from finances.models import Facture

    base = Facture.objects.select_related("societe_emettrice", "societe_cliente", "client", "demande").filter(est_avoir=False)
    impayees = list(base.filter(statut__in=["non_payee", "partielle"]).order_by("date", "pk"))
    brouillons = list(base.filter(statut="brouillon").order_by("-pk"))
    return {"impayees": impayees, "brouillons": brouillons, "nombre": len(impayees) + len(brouillons)}


class FormEncaissement(forms.Form):
    QUOI = [("tout", "Il paie tout le reste"), ("avance", "Il paie une avance (une partie)")]
    quoi = forms.ChoiceField(label="Que paie le client ?", choices=QUOI, widget=forms.RadioSelect, initial="tout")
    date = forms.DateField(label="Date du paiement", widget=forms.DateInput(attrs={"type": "date"}))
    montant = forms.DecimalField(label="Montant reçu (Ar)", min_value=Decimal("0.01"), decimal_places=2, required=False)
    mode = forms.ModelChoiceField(label="Mode de paiement", queryset=None, empty_label=None)
    reference_externe = forms.CharField(label="N° de chèque / référence MVola, Orange Money, virement…", required=False)
    payeur = forms.CharField(label="Payé par (nom de la personne) — facultatif", required=False)
    justificatif = forms.FileField(label="Justificatif (reçu, capture, bordereau…) — facultatif", required=False)
    observations = forms.CharField(label="Observations", required=False, widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, reste=None, **kwargs):
        from finances.models import ModePaiement

        super().__init__(*args, **kwargs)
        ordre = ["Espèces", "MVola", "Orange Money", "Airtel Money", "Chèque", "Virement bancaire", "Carte bancaire"]
        modes = list(ModePaiement.objects.filter(actif=True).exclude(nom="Carte carburant"))
        modes.sort(key=lambda m: (ordre.index(m.nom) if m.nom in ordre else 99, m.nom))
        self.fields["mode"].queryset = ModePaiement.objects.filter(pk__in=[m.pk for m in modes])
        self.fields["mode"].choices = [(m.pk, m.nom) for m in modes]
        self.reste = reste
        for nom, f in self.fields.items():
            if nom != "quoi":
                f.widget.attrs.setdefault("class", "inp")

    def clean(self):
        cd = super().clean()
        if cd.get("quoi") == "tout" and self.reste is not None:
            cd["montant"] = self.reste
        elif cd.get("quoi") == "avance":
            if not cd.get("montant"):
                self.add_error("montant", "Écrivez le montant de l'avance.")
            elif self.reste is not None and cd["montant"] >= self.reste:
                reste = f"{self.reste:,.0f}".replace(",", " ")
                self.add_error("montant", f"Une avance doit être inférieure au reste à payer ({reste} Ar). "
                                          "Pour tout payer, choisissez « Il paie tout le reste ».")
        return cd


@login_required
def encaisser(request, pk):
    """Paiement total (la facture est validée si besoin) ou avance (la facture brouillon reste modifiable)."""
    from finances.models import Facture, ModePaiement, Paiement

    f = get_object_or_404(Facture, pk=pk)
    if not request.user.has_perm("finances.add_paiement"):
        raise PermissionDenied
    brouillon = f.statut == "brouillon"
    if f.statut in ("payee", "annulee") or f.est_avoir:
        messages.info(request, f"La facture {f.numero or f.pk} est « {f.get_statut_display()} » : rien à encaisser.")
        return redirect("fiche", cle="factures", pk=f.pk)
    if brouillon:
        f.recalculer()
    reste = f.reste_a_payer
    if reste <= 0:
        messages.info(request, "Cette facture est déjà entièrement payée.")
        return redirect("fiche", cle="factures", pk=f.pk)
    especes = ModePaiement.objects.filter(nom__iexact="Espèces").first()
    form = FormEncaissement(request.POST or None, request.FILES or None, reste=reste,
                            initial={"date": timezone.localdate().isoformat(), "quoi": "tout",
                                     "montant": int(reste) if reste == int(reste) else reste,
                                     "mode": especes.pk if especes else None})
    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data
        valider = brouillon and cd["quoi"] == "tout"
        if valider and not request.user.has_perm("finances.change_facture"):
            raise PermissionDenied
        try:
            with transaction.atomic():
                if valider:
                    f.valider(request.user)
                    f.refresh_from_db()
                p = Paiement(facture=f, date=cd["date"], montant=cd["montant"], mode=cd["mode"], payeur=cd["payeur"],
                             reference_externe=cd["reference_externe"], justificatif=cd["justificatif"] or "",
                             observations=cd["observations"], responsable=request.user)
                p.full_clean()
                p.save()
                JournalActivite.ecrire("creation", p, request.user, module="finances",
                                       motif=f"{p.get_nature_display()} sur {f.numero or 'brouillon n°' + str(f.pk)}")
        except ValidationError as e:
            for champ, erreurs in getattr(e, "message_dict", {"__all__": e.messages}).items():
                for err in erreurs:
                    form.add_error(champ if champ in form.fields else None, err)
            messages.error(request, " ".join(e.messages))
        else:
            f.refresh_from_db()
            debut = f"Facture validée sous le numéro {f.numero}. " if valider else ""
            if f.statut == "payee":
                fin_txt = "La facture est entièrement payée."
            elif f.statut == "brouillon":
                fin_txt = (f"Avance enregistrée. Reste à payer : {f.reste_a_payer:,.0f} Ar. La facture reste en brouillon : "
                           "elle se mettra à jour avec les km réels au retour, puis vous encaisserez le reste.")
            else:
                fin_txt = f"Reste à payer : {f.reste_a_payer:,.0f} Ar."
            messages.success(request, (f"{debut}{p.get_nature_display()} de {cd['montant']:,.0f} Ar ({cd['mode']}) enregistré(e) : "
                                       f"l'argent est entré dans la caisse. {fin_txt}").replace(",", " "))
            return redirect("fiche", cle="factures", pk=f.pk)
    nom = f.numero or ("brouillon n°" + str(f.pk))
    client = f.societe_cliente or f.client or "—"
    aide = (f"Facturée à {client} · total {f.total:,.0f} Ar · déjà payé {f.montant_paye:,.0f} Ar · reste {reste:,.0f} Ar."
            .replace(",", " "))
    return render(request, "interface/encaisser.html", {
        "titre": f"Encaisser la facture {nom}", "f": f, "form": form, "aide": aide, "brouillon": brouillon,
        "reste": reste, "paiements": f.paiements.filter(statut="valide").select_related("mode").order_by("date", "pk")})


def _filtres(societe, mode):
    f = {}
    if societe:
        f["societe_id"] = societe
    if mode:
        f["mode_id"] = mode
    return f


@login_required
def caisse(request):
    from core.models import Societe
    from finances.models import ModePaiement, MouvementCaisse

    if not request.user.has_perm("finances.view_mouvementcaisse"):
        raise PermissionDenied
    auj = timezone.localdate()
    try:
        debut = dt.date.fromisoformat(request.GET["du"]) if request.GET.get("du") else auj.replace(day=1)
        fin = dt.date.fromisoformat(request.GET["au"]) if request.GET.get("au") else auj
    except ValueError:
        debut, fin = auj.replace(day=1), auj
    societe = int(request.GET["societe"]) if request.GET.get("societe", "").isdigit() else None
    mode = int(request.GET["mode"]) if request.GET.get("mode", "").isdigit() else None
    vue = request.GET.get("vue", "tout")
    f = _filtres(societe, mode)
    report = MouvementCaisse.solde(jusquau=debut - dt.timedelta(days=1), **f)
    qs = (MouvementCaisse.objects.filter(date__gte=debut, date__lte=fin, **f)
          .select_related("mode", "societe").order_by("date", "pk"))
    lignes, solde = [], report
    for m in qs:
        solde += m.montant_signe
        lignes.append({"m": m, "solde": solde})
    total_e = sum((l["m"].montant for l in lignes if l["m"].sens == "entree"), ZERO)
    total_s = sum((l["m"].montant for l in lignes if l["m"].sens == "sortie"), ZERO)
    visibles = [l for l in lignes if vue == "tout" or l["m"].sens == vue]
    if request.GET.get("export") in ("excel", "pdf"):
        args = (visibles, debut, fin, report, total_e, total_s, solde)
        return _excel(*args) if request.GET["export"] == "excel" else _pdf(request, *args)
    params = request.GET.copy()
    for k in ("vue", "export"):
        params.pop(k, None)
    onglets = []
    for cle, lib, ic in [("tout", "Tout", "layers"), ("entree", "Entrées", "arrow-down-left"), ("sortie", "Sorties", "arrow-up-right")]:
        p = params.copy()
        p["vue"] = cle
        onglets.append({"libelle": lib, "icone": ic, "url": "?" + p.urlencode(), "actif": vue == cle})
    exp = request.GET.copy()
    exp["export"] = "excel"
    pdf = request.GET.copy()
    pdf["export"] = "pdf"
    attente = factures_a_encaisser()["nombre"] if request.user.has_perm("finances.add_paiement") else 0
    return render(request, "interface/caisse.html", {
        "titre": "Caisse", "lignes": visibles, "report": report, "total_entrees": total_e, "total_sorties": total_s,
        "solde": solde, "solde_actuel": MouvementCaisse.solde(**f), "du": debut, "au": fin,
        "societes": Societe.objects.all(), "modes": ModePaiement.objects.filter(actif=True),
        "societe": societe, "mode": mode, "onglets": onglets, "url_excel": "?" + exp.urlencode(), "url_pdf": "?" + pdf.urlencode(),
        "peut_ajouter": request.user.has_perm("finances.add_mouvementcaisse"),
        "sans_ouverture": not MouvementCaisse.objects.filter(categorie="Solde d'ouverture").exists(),
        "attente": attente,
    })


def _ligne(l):
    m = l["m"]
    return [m.date, m.numero, m.categorie, m.libelle, m.beneficiaire, m.societe.sigle if m.societe_id else "",
            str(m.mode) if m.mode_id else "", float(m.montant) if m.sens == "entree" else None,
            float(m.montant) if m.sens == "sortie" else None, float(l["solde"])]


def _excel(lignes, debut, fin, report, total_e, total_s, solde):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "Caisse"
    ws.append([f"JOURNAL DE CAISSE du {debut:%d/%m/%Y} au {fin:%d/%m/%Y}"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([])
    ws.append(["Date", "N°", "Catégorie", "Libellé", "Payé par / à", "Société", "Mode", "Entrée (Ar)", "Sortie (Ar)", "Solde (Ar)"])
    for c in ws[3]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1E3A8A")
    ws.append(["", "", "", "Solde reporté", "", "", "", None, None, float(report)])
    for l in lignes:
        ws.append(_ligne(l))
    ws.append(["", "", "", "TOTAL DE LA PÉRIODE", "", "", "", float(total_e), float(total_s), float(solde)])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    for row in ws.iter_rows(min_row=4):
        row[0].number_format = "DD/MM/YYYY"
        for c in row[7:10]:
            c.number_format = '#,##0 "Ar"'
            c.alignment = Alignment(horizontal="right")
    for col, w in zip("ABCDEFGHIJ", (12, 16, 22, 44, 20, 10, 16, 15, 15, 15)):
        ws.column_dimensions[col].width = w
    flux = io.BytesIO()
    wb.save(flux)
    r = HttpResponse(flux.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    r["Content-Disposition"] = f'attachment; filename="Caisse {debut:%d-%m-%Y} au {fin:%d-%m-%Y}.xlsx"'
    return r


def _pdf(request, lignes, debut, fin, report, total_e, total_s, solde):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from .pdf import _polices

    _polices()
    ar = lambda v: f"{v:,.0f} Ar".replace(",", " ") if v not in (None, "") else ""
    p = ParagraphStyle("p", fontName="FM", fontSize=8.5, leading=11)
    t = ParagraphStyle("t", fontName="FMB", fontSize=15, leading=19)
    esc = lambda x: str(x).replace("&", "&amp;").replace("<", "&lt;")
    donnees = [["Date", "N°", "Catégorie", "Libellé", "Mode", "Entrée", "Sortie", "Solde"],
               ["", "", "", "Solde reporté", "", "", "", ar(report)]]
    for l in lignes:
        m = l["m"]
        donnees.append([m.date.strftime("%d/%m/%Y"), m.numero, Paragraph(esc(m.categorie), p), Paragraph(esc(m.libelle), p),
                        str(m.mode or ""), ar(m.montant) if m.sens == "entree" else "", ar(m.montant) if m.sens == "sortie" else "",
                        ar(l["solde"])])
    donnees.append(["", "", "", "TOTAL DE LA PÉRIODE", "", ar(total_e), ar(total_s), ar(solde)])
    tb = Table(donnees, colWidths=[22 * mm, 30 * mm, 38 * mm, 88 * mm, 26 * mm, 26 * mm, 26 * mm, 28 * mm], repeatRows=1)
    tb.setStyle(TableStyle([("FONT", (0, 0), (-1, -1), "FM", 8.5), ("FONT", (0, 0), (-1, 0), "FMB", 8.5),
                            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E3A8A")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                            ("FONT", (0, -1), (-1, -1), "FMB", 9), ("ALIGN", (5, 0), (-1, -1), "RIGHT"),
                            ("TEXTCOLOR", (5, 1), (5, -1), colors.HexColor("#047857")), ("TEXTCOLOR", (6, 1), (6, -1), colors.HexColor("#B91C1C")),
                            ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#CBD5E1")), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    flux = io.BytesIO()
    SimpleDocTemplate(flux, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm, topMargin=12 * mm, bottomMargin=12 * mm,
                      title="Journal de caisse").build([
        Paragraph(f"Journal de caisse du {debut:%d/%m/%Y} au {fin:%d/%m/%Y}", t),
        Paragraph(f"Édité le {timezone.localtime():%d/%m/%Y à %H:%M} par {esc(request.user.get_full_name() or request.user.username)}", p),
        Spacer(1, 8), tb])
    r = HttpResponse(flux.getvalue(), content_type="application/pdf")
    r["Content-Disposition"] = f'attachment; filename="Caisse {debut:%d-%m-%Y} au {fin:%d-%m-%Y}.pdf"'
    return r
