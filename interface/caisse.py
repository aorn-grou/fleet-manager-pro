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

from core.models import JournalActivite, Parametre

CLE_SOLDE = "caisse_solde_initial"
ZERO = Decimal(0)


def factures_a_encaisser():
    from finances.models import Facture

    base = Facture.objects.select_related("societe_emettrice", "societe_cliente", "client", "demande").filter(est_avoir=False)
    impayees = list(base.filter(statut__in=["non_payee", "partielle"]).order_by("date", "pk"))
    brouillons = list(base.filter(statut="brouillon").order_by("-pk"))
    return {"impayees": impayees, "brouillons": brouillons, "nombre": len(impayees) + len(brouillons)}


class FormEncaissement(forms.Form):
    date = forms.DateField(label="Date du paiement", widget=forms.DateInput(attrs={"type": "date"}))
    montant = forms.DecimalField(label="Montant reçu (Ar)", min_value=Decimal("0.01"), decimal_places=2)
    mode = forms.ModelChoiceField(label="Mode de paiement", queryset=None, empty_label=None)
    justificatif = forms.FileField(label="Justificatif (reçu, bordereau…) — facultatif", required=False)
    observations = forms.CharField(label="Observations (n° de chèque, référence du virement…)", required=False,
                                   widget=forms.Textarea(attrs={"rows": 2}))

    def __init__(self, *args, **kwargs):
        from finances.models import ModePaiement

        super().__init__(*args, **kwargs)
        self.fields["mode"].queryset = ModePaiement.objects.filter(actif=True).order_by("nom")
        for f in self.fields.values():
            f.widget.attrs.setdefault("class", "inp")


@login_required
def encaisser(request, pk):
    """Valide la facture si elle est en brouillon, puis enregistre le paiement — en une seule fois."""
    from finances.models import Facture, ModePaiement, Paiement

    f = get_object_or_404(Facture, pk=pk)
    if not request.user.has_perm("finances.add_paiement"):
        raise PermissionDenied
    a_valider = f.statut == "brouillon"
    if a_valider and not request.user.has_perm("finances.change_facture"):
        raise PermissionDenied
    if f.statut in ("payee", "annulee") or f.est_avoir:
        messages.info(request, f"La facture {f.numero or f.pk} est « {f.get_statut_display()} » : rien à encaisser.")
        return redirect("fiche", cle="factures", pk=f.pk)
    if a_valider:
        f.recalculer()
    reste = f.reste_a_payer
    especes = ModePaiement.objects.filter(nom__iexact="Espèces").first()
    form = FormEncaissement(request.POST or None, request.FILES or None,
                            initial={"date": timezone.localdate().isoformat(), "montant": int(reste) if reste == int(reste) else reste, "mode": especes.pk if especes else None})
    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data
        try:
            with transaction.atomic():
                if a_valider:
                    f.valider(request.user)
                    f.refresh_from_db()
                p = Paiement(facture=f, date=cd["date"], montant=cd["montant"], mode=cd["mode"],
                             justificatif=cd["justificatif"] or "", observations=cd["observations"], responsable=request.user)
                p.full_clean()
                p.save()
                JournalActivite.ecrire("creation", p, request.user, module="finances", motif=f"Encaissement de {f.numero}")
        except ValidationError as e:
            for champ, erreurs in getattr(e, "message_dict", {"__all__": e.messages}).items():
                for err in erreurs:
                    form.add_error(champ if champ in form.fields else None, err)
            messages.error(request, " ".join(e.messages))
        else:
            f.refresh_from_db()
            debut = f"Facture validée sous le numéro {f.numero}. " if a_valider else ""
            messages.success(request, (f"{debut}Paiement de {cd['montant']:,.0f} Ar enregistré : il est entré dans la caisse. "
                                       + ("La facture est payée." if f.statut == "payee"
                                          else f"Reste à payer : {f.reste_a_payer:,.0f} Ar.")).replace(",", " "))
            return redirect("fiche", cle="factures", pk=f.pk)
    titre = ("Valider et encaisser" if a_valider else "Encaisser") + f" la facture {f.numero or ('brouillon n°' + str(f.pk))}"
    client = f.societe_cliente or f.client or "—"
    aide = (f"Facturée à {client} · total {f.total:,.0f} Ar · déjà payé {f.montant_paye:,.0f} Ar · reste {reste:,.0f} Ar."
            .replace(",", " "))
    if a_valider:
        aide += " En enregistrant, la facture reçoit son numéro définitif puis le paiement est ajouté à la caisse."
    return render(request, "interface/encaisser.html", {"titre": titre, "f": f, "form": form, "aide": aide, "a_valider": a_valider})


def mouvements(debut, fin, societe=None, mode=None):
    """Entrées (paiements) et sorties (dépenses) de la période, dans l'ordre des dates."""
    from finances.models import Depense, Paiement

    entrees = Paiement.objects.filter(statut="valide", date__gte=debut, date__lte=fin).select_related(
        "facture", "facture__societe_emettrice", "facture__societe_cliente", "facture__client", "mode")
    sorties = Depense.objects.filter(date__gte=debut, date__lte=fin).select_related("categorie", "vehicule", "vehicule__societe",
                                                                                  "mode_paiement")
    if societe:
        entrees = entrees.filter(facture__societe_emettrice_id=societe)
        sorties = sorties.filter(vehicule__societe_id=societe)
    if mode:
        entrees = entrees.filter(mode_id=mode)
        sorties = sorties.filter(mode_paiement_id=mode)
    lignes = []
    for p in entrees:
        f = p.facture
        qui = f.societe_cliente.sigle if f.societe_cliente_id else (str(f.client) if f.client_id else "")
        lignes.append({"date": p.date, "sens": "entree", "libelle": f"Paiement facture {f.numero or ''}" + (f" — {qui}" if qui else ""),
                       "reference": p.reference, "mode": str(p.mode), "entree": p.montant, "sortie": None,
                       "url": f"/m/paiements/{p.pk}/", "societe": f.societe_emettrice.sigle if f.societe_emettrice_id else ""})
    for d in sorties:
        lignes.append({"date": d.date, "sens": "sortie", "libelle": f"{d.categorie} — {d.vehicule.immatriculation}"
                                                                  + (f" ({d.fournisseur})" if d.fournisseur else ""),
                       "reference": f"Dépense n°{d.pk}", "mode": str(d.mode_paiement or "—"), "entree": None, "sortie": d.montant,
                       "url": f"/m/depenses/{d.pk}/", "societe": d.vehicule.societe.sigle if d.vehicule.societe_id else ""})
    lignes.sort(key=lambda x: (x["date"], 0 if x["sens"] == "entree" else 1, x["reference"]))
    return lignes


def _report(debut, societe, mode):
    """Solde avant la période = solde initial + entrées − sorties antérieures."""
    initial = Decimal(str(Parametre.get(CLE_SOLDE, 0) or 0)) if not societe and not mode else ZERO
    avant = mouvements(dt.date(2000, 1, 1), debut - dt.timedelta(days=1), societe, mode)
    return initial + sum((l["entree"] or ZERO) - (l["sortie"] or ZERO) for l in avant)


@login_required
def caisse(request):
    from core.models import Societe
    from finances.models import ModePaiement

    if not (request.user.has_perm("finances.view_paiement") or request.user.has_perm("finances.view_depense")):
        raise PermissionDenied
    auj = timezone.localdate()
    if request.method == "POST" and request.user.has_perm("core.change_entreprise"):
        try:
            v = Decimal(request.POST.get("solde_initial", "0").replace(" ", "").replace(",", ".") or "0")
            p, _ = Parametre.objects.get_or_create(cle=CLE_SOLDE, defaults={"valeur": 0, "description": "Solde de départ de la caisse"})
            p.valeur = float(v)
            p.save()
            messages.success(request, f"Solde de départ de la caisse : {v:,.0f} Ar.".replace(",", " "))
        except Exception:
            messages.error(request, "Montant du solde de départ invalide.")
        return redirect(request.get_full_path())
    try:
        debut = dt.date.fromisoformat(request.GET["du"]) if request.GET.get("du") else auj.replace(day=1)
        fin = dt.date.fromisoformat(request.GET["au"]) if request.GET.get("au") else auj
    except ValueError:
        debut, fin = auj.replace(day=1), auj
    societe = int(request.GET["societe"]) if request.GET.get("societe", "").isdigit() else None
    mode = int(request.GET["mode"]) if request.GET.get("mode", "").isdigit() else None
    vue = request.GET.get("vue", "tout")
    report = _report(debut, societe, mode)
    lignes = mouvements(debut, fin, societe, mode)
    solde = report
    for l in lignes:
        solde += (l["entree"] or ZERO) - (l["sortie"] or ZERO)
        l["solde"] = solde
    total_e = sum((l["entree"] or ZERO) for l in lignes)
    total_s = sum((l["sortie"] or ZERO) for l in lignes)
    visibles = [l for l in lignes if vue == "tout" or l["sens"] == vue]
    if request.GET.get("export") == "excel":
        return _excel(visibles, debut, fin, report, total_e, total_s, solde)
    params = request.GET.copy()
    params.pop("vue", None)
    params.pop("export", None)
    onglets = []
    for cle, lib, ic in [("tout", "Tout", "layers"), ("entree", "Entrées", "arrow-down-left"), ("sortie", "Sorties (dépenses)", "arrow-up-right")]:
        p = params.copy()
        p["vue"] = cle
        onglets.append({"libelle": lib, "icone": ic, "url": "?" + p.urlencode(), "actif": vue == cle})
    exp = request.GET.copy()
    exp["export"] = "excel"
    return render(request, "interface/caisse.html", {
        "titre": "Caisse", "lignes": visibles, "report": report, "total_entrees": total_e, "total_sorties": total_s,
        "solde": solde, "du": debut, "au": fin, "societes": Societe.objects.all(), "modes": ModePaiement.objects.filter(actif=True),
        "societe": societe, "mode": mode, "onglets": onglets, "url_excel": "?" + exp.urlencode(),
        "solde_initial": Parametre.get(CLE_SOLDE, 0) or 0, "peut_regler": request.user.has_perm("core.change_entreprise"),
        "a_encaisser": factures_a_encaisser() if request.user.has_perm("finances.add_paiement") else None,
    })


def _excel(lignes, debut, fin, report, total_e, total_s, solde):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "Caisse"
    ws.append([f"CAISSE du {debut:%d/%m/%Y} au {fin:%d/%m/%Y}"])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([])
    ws.append(["Date", "Libellé", "Référence", "Société", "Mode", "Entrée (Ar)", "Sortie (Ar)", "Solde (Ar)"])
    for c in ws[3]:
        c.font, c.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1E3A8A")
    ws.append(["", "Solde reporté", "", "", "", None, None, float(report)])
    for l in lignes:
        ws.append([l["date"], l["libelle"], l["reference"], l["societe"], l["mode"],
                   float(l["entree"]) if l["entree"] else None, float(l["sortie"]) if l["sortie"] else None, float(l["solde"])])
    ws.append(["", "TOTAL", "", "", "", float(total_e), float(total_s), float(solde)])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    for row in ws.iter_rows(min_row=4):
        row[0].number_format = "DD/MM/YYYY"
        for c in row[5:8]:
            c.number_format = '#,##0 "Ar"'
            c.alignment = Alignment(horizontal="right")
    for col, w in zip("ABCDEFGH", (12, 48, 16, 10, 16, 16, 16, 16)):
        ws.column_dimensions[col].width = w
    flux = io.BytesIO()
    wb.save(flux)
    r = HttpResponse(flux.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    r["Content-Disposition"] = f'attachment; filename="Caisse {debut:%d-%m-%Y} au {fin:%d-%m-%Y}.xlsx"'
    return r
