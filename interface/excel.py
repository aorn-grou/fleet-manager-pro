"""Import / export Excel générique pour tous les modules de la liste.

- Exporter : la liste affichée (avec ses filtres) dans un fichier .xlsx propre.
- Modèle : un fichier vide avec les bonnes colonnes et une feuille d'aide (valeurs acceptées).
- Importer : chaque ligne passe par le même formulaire que la saisie à la main (mêmes contrôles),
  d'abord en vérification (rien n'est enregistré), puis en importation des lignes valides.
"""
import datetime as dt
import io
import unicodedata
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.files.base import ContentFile
from django.db import models, transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from core.models import JournalActivite, LotImportation

from .outils import formulaire

ENTETE = PatternFill("solid", fgColor="1E3A8A")
OBLIG = PatternFill("solid", fgColor="B91C1C")
CLES_TEXTE = ("immatriculation", "matricule", "numero", "code", "sigle", "nom", "username")
MAX_LIGNES = 2000


def _norm(t):
    t = unicodedata.normalize("NFKD", str(t or "")).encode("ascii", "ignore").decode().lower()
    return " ".join(t.replace("*", " ").replace("_", " ").split())


def _module(cle, request, perm):
    from .registre import PAR_CLE

    module = PAR_CLE.get(cle)
    if not module or not request.user.has_perm(module.perm(perm)):
        raise PermissionDenied
    return module


def _libelle(f):
    return str(f.verbose_name)[:1].upper() + str(f.verbose_name)[1:]


def _nom_fichier(module, suffixe):
    return f"{module.cle}-{suffixe}-{timezone.localdate():%Y-%m-%d}.xlsx"


def _reponse(wb, nom):
    flux = io.BytesIO()
    wb.save(flux)
    r = HttpResponse(flux.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    r["Content-Disposition"] = f'attachment; filename="{nom}"'
    return r


def _mettre_en_forme(ws, entetes, obligatoires=()):
    ws.append(entetes)
    for i, titre in enumerate(entetes, 1):
        c = ws.cell(row=1, column=i)
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = OBLIG if titre in obligatoires else ENTETE
        c.alignment = Alignment(vertical="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(i)].width = max(14, min(42, len(str(titre)) + 6))
    ws.row_dimensions[1].height = 30
    ws.freeze_panes = "A2"


# --------------------------------------------------------------------------- export
def _champs_export(model):
    exclus = {"id", "cree_par", "modifie_par"}
    res = []
    for f in model._meta.get_fields():
        if f.auto_created and not f.concrete:
            continue
        if f.name in exclus or isinstance(f, (models.FileField, models.JSONField)) or f.one_to_many or f.one_to_one and f.auto_created:
            continue
        if getattr(f, "concrete", False) or f.many_to_many:
            res.append(f)
    return res


def _cellule(obj, f):
    if f.many_to_many:
        return ", ".join(str(o) for o in getattr(obj, f.name).all())
    v = getattr(obj, f.name, None)
    if f.choices and v not in (None, ""):
        return getattr(obj, f"get_{f.name}_display")()
    if isinstance(v, models.Model):
        return str(v)
    if isinstance(v, dt.datetime):
        return timezone.localtime(v).replace(tzinfo=None) if timezone.is_aware(v) else v
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, bool):
        return "Oui" if v else "Non"
    return v


@login_required
def exporter(request, cle):
    from .views import filtrer_liste

    module = _module(cle, request, "view")
    qs, _q, _f = filtrer_liste(request, module)
    champs = _champs_export(module.model)
    wb = Workbook()
    ws = wb.active
    ws.title = str(module.titre)[:31]
    _mettre_en_forme(ws, [_libelle(f) for f in champs])
    for obj in qs[:20000]:
        ws.append([_cellule(obj, f) for f in champs])
    for i, f in enumerate(champs, 1):
        if isinstance(f, models.DateTimeField):
            for (c,) in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                c.number_format = "DD/MM/YYYY HH:MM"
        elif isinstance(f, models.DateField):
            for (c,) in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                c.number_format = "DD/MM/YYYY"
        elif isinstance(f, models.DecimalField):
            for (c,) in ws.iter_rows(min_row=2, min_col=i, max_col=i):
                c.number_format = "# ##0.##"
    ws.auto_filter.ref = ws.dimensions
    JournalActivite.ecrire("exportation", None, request.user, module=module.cle, motif=f"Export Excel de {qs.count()} ligne(s)")
    return _reponse(wb, _nom_fichier(module, "export"))


# --------------------------------------------------------------------------- modèle
def _champs_import(module):
    Form = formulaire(module)
    form = Form()
    return [(nom, champ, module.model._meta.get_field(nom)) for nom, champ in form.fields.items()
            if not isinstance(module.model._meta.get_field(nom), models.FileField)]


def _valeurs_acceptees(f, champ):
    if f.choices:
        return " / ".join(str(l) for _k, l in f.choices)
    if f.is_relation:
        noms = [str(o) for o in f.related_model.objects.all()[:30]]
        return ("Au choix : " + " / ".join(noms)) if noms else "Créez d'abord cette donnée dans le logiciel"
    if isinstance(f, models.BooleanField):
        return "Oui / Non"
    if isinstance(f, models.DateTimeField):
        return "Date et heure, ex. 25/12/2026 08:30"
    if isinstance(f, models.DateField):
        return "Date, ex. 25/12/2026"
    if isinstance(f, (models.DecimalField, models.IntegerField, models.PositiveIntegerField)):
        return "Nombre, sans espace ni « Ar »"
    return "Texte"


@login_required
def modele(request, cle):
    module = _module(cle, request, "add")
    champs = _champs_import(module)
    oblig = [_libelle(f) + " *" for _n, c, f in champs if c.required]
    entetes = [_libelle(f) + (" *" if c.required else "") for _n, c, f in champs]
    wb = Workbook()
    ws = wb.active
    ws.title = "À remplir"
    _mettre_en_forme(ws, entetes, oblig)
    aide = wb.create_sheet("Aide")
    _mettre_en_forme(aide, ["Colonne", "Obligatoire", "Valeurs acceptées", "Explication"])
    for _n, c, f in champs:
        aide.append([_libelle(f), "Oui" if c.required else "Non", _valeurs_acceptees(f, c), str(f.help_text or "")])
    aide.column_dimensions["C"].width = 70
    aide.column_dimensions["D"].width = 50
    for row in aide.iter_rows(min_row=2):
        for c in row:
            c.alignment = Alignment(wrap_text=True, vertical="top")
    aide.append([])
    aide.append(["Les colonnes en rouge (*) sont obligatoires. Une ligne = un élément. Ne changez pas les titres de la ligne 1."])
    return _reponse(wb, _nom_fichier(module, "modele"))


# --------------------------------------------------------------------------- import
def _trouver_objet(Model, texte):
    t = str(texte).strip()
    if not t:
        return None
    nt = _norm(t)
    for o in Model.objects.all()[:5000]:
        if _norm(str(o)) == nt:
            return o
    for cle in CLES_TEXTE:
        try:
            Model._meta.get_field(cle)
        except Exception:
            continue
        o = Model.objects.filter(**{f"{cle}__iexact": t}).first()
        if o:
            return o
    for o in Model.objects.all()[:5000]:  # début du libellé : « 5548 TBF » pour « 5548 TBF — Mitsubishi L200 »
        if _norm(str(o)).startswith(nt):
            return o
    return None


def _convertir(f, v):
    """Valeur de cellule → valeur de formulaire. Renvoie (valeur, erreur)."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return ("" if not f.many_to_many else []), None
    if f.many_to_many:
        pks = []
        for morceau in str(v).replace(";", ",").split(","):
            if morceau.strip():
                o = _trouver_objet(f.related_model, morceau)
                if not o:
                    return None, f"« {morceau.strip()} » introuvable dans {f.related_model._meta.verbose_name_plural}"
                pks.append(o.pk)
        return pks, None
    if f.is_relation:
        o = _trouver_objet(f.related_model, v)
        return (o.pk, None) if o else (None, f"« {v} » introuvable dans {f.related_model._meta.verbose_name_plural}")
    if f.choices:
        for k, l in f.choices:
            if _norm(v) in (_norm(k), _norm(l)):
                return k, None
        return None, f"« {v} » n'est pas une valeur possible ({' / '.join(str(l) for _k, l in f.choices)})"
    if isinstance(f, models.BooleanField):
        return ("on" if _norm(v) in ("oui", "o", "yes", "1", "vrai", "x", "true") else ""), None
    if isinstance(f, models.DateTimeField):
        if isinstance(v, dt.datetime):
            return v.strftime("%Y-%m-%dT%H:%M"), None
        if isinstance(v, dt.date):
            return f"{v:%Y-%m-%d}T08:00", None
        for fmt in ("%d/%m/%Y %H:%M", "%d/%m/%Y %Hh%M", "%d/%m/%Y", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
            try:
                return dt.datetime.strptime(str(v).strip(), fmt).strftime("%Y-%m-%dT%H:%M"), None
            except ValueError:
                pass
        return None, f"date et heure illisible « {v} » (ex. 25/12/2026 08:30)"
    if isinstance(f, models.DateField):
        if isinstance(v, (dt.datetime, dt.date)):
            return v.strftime("%Y-%m-%d"), None
        for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y"):
            try:
                return dt.datetime.strptime(str(v).strip(), fmt).strftime("%Y-%m-%d"), None
            except ValueError:
                pass
        return None, f"date illisible « {v} » (ex. 25/12/2026)"
    if isinstance(f, (models.DecimalField, models.IntegerField, models.PositiveIntegerField, models.FloatField)):
        if isinstance(v, (int, float, Decimal)):
            return str(v), None
        brut = str(v).replace(" ", "").replace("\xa0", "").replace(" ", "").replace("Ar", "").replace(",", ".")
        try:
            Decimal(brut)
            return brut, None
        except InvalidOperation:
            return None, f"nombre illisible « {v} »"
    return str(v).strip(), None


def _analyser(module, contenu, user):
    """Lit le fichier et valide chaque ligne avec le formulaire du module. Ne sauvegarde rien."""
    wb = load_workbook(io.BytesIO(contenu), data_only=True, read_only=True)
    ws = wb.worksheets[0]
    lignes = ws.iter_rows(values_only=True)
    try:
        titres = next(lignes)
    except StopIteration:
        return [], ["Le fichier est vide."]
    champs = _champs_import(module)
    index = {}
    for nom, c, f in champs:
        cibles = {_norm(nom), _norm(f.verbose_name)}
        for i, t in enumerate(titres):
            if _norm(t) in cibles:
                index[nom] = i
    manquantes = [_libelle(f) for nom, c, f in champs if c.required and nom not in index and not f.has_default()
                  and nom not in ("demandeur", "evaluateur", "responsable", "responsable_suivi")]
    if not index:
        return [], ["Aucune colonne reconnue : utilisez le modèle Excel téléchargé depuis cette page."]
    Form = formulaire(module)
    resultats = []
    for n, valeurs in enumerate(lignes, start=2):
        if n > MAX_LIGNES + 1:
            break
        if not valeurs or all(v in (None, "") for v in valeurs):
            continue
        donnees, erreurs = {}, []
        for nom, c, f in champs:
            if nom in index:
                v = valeurs[index[nom]] if index[nom] < len(valeurs) else None
                val, err = _convertir(f, v)
                if err:
                    erreurs.append(f"{_libelle(f)} : {err}")
                elif f.many_to_many:
                    donnees[nom] = val
                elif val != "":
                    donnees[nom] = val
            elif nom in ("demandeur", "evaluateur", "responsable", "responsable_suivi"):
                donnees[nom] = user.pk
            if nom not in donnees and f.has_default() and not isinstance(f, models.BooleanField) and not f.many_to_many:
                d = f.get_default()
                if d not in (None, ""):
                    donnees[nom] = d.pk if isinstance(d, models.Model) else d
        if not erreurs:
            form = Form(data=_querydict(donnees))
            if not form.is_valid():
                for champ, errs in form.errors.items():
                    lib = _libelle(module.model._meta.get_field(champ)) if champ != "__all__" else "Ligne"
                    erreurs += [f"{lib} : {e}" for e in errs]
        resultats.append({"ligne": n, "donnees": donnees, "erreurs": erreurs,
                          "apercu": " · ".join(str(valeurs[i]) for i in list(index.values())[:3] if i < len(valeurs) and valeurs[i] not in (None, ""))})
    alertes = [f"Colonnes obligatoires absentes : {', '.join(manquantes)}"] if manquantes else []
    return resultats, alertes


def _querydict(donnees):
    from django.http import QueryDict

    q = QueryDict(mutable=True)
    for k, v in donnees.items():
        if isinstance(v, list):
            q.setlist(k, [str(x) for x in v])
        else:
            q[k] = str(v)
    return q


@login_required
def importer(request, cle):
    module = _module(cle, request, "add")
    if module.lecture_seule:
        raise PermissionDenied
    ctx = {"module": module, "titre": f"Importer — {module.titre}"}
    if request.method == "POST" and request.POST.get("etape") == "confirmer":
        lot = get_object_or_404(LotImportation, pk=request.POST.get("lot"), cree_par=request.user, statut="simule")
        resultats, _alertes = _analyser(module, lot.fichier.read(), request.user)
        Form = formulaire(module)
        crees = 0
        rapport = []
        for r in resultats:
            if r["erreurs"]:
                continue
            form = Form(data=_querydict(r["donnees"]))
            try:
                with transaction.atomic():
                    if form.is_valid():
                        obj = form.save(commit=False)
                        if hasattr(obj, "cree_par_id"):
                            obj.cree_par = request.user
                        obj.save()
                        form.save_m2m()
                        crees += 1
                    else:
                        rapport.append({"ligne": r["ligne"], "erreurs": [str(e) for e in form.errors.values()]})
            except Exception as e:  # une ligne en échec n'arrête pas les autres
                rapport.append({"ligne": r["ligne"], "erreurs": [str(e)]})
        lot.statut, lot.nb_importees, lot.rapport_erreurs, lot.confirme_par = "importe", crees, rapport, request.user
        lot.save()
        JournalActivite.ecrire("importation", lot, request.user, module=module.cle, motif=f"{crees} ligne(s) importée(s)")
        messages.success(request, f"{crees} élément{'s' if crees > 1 else ''} importé{'s' if crees > 1 else ''} depuis Excel.")
        if rapport:
            messages.warning(request, f"{len(rapport)} ligne(s) non importée(s) : vérifiez-les puis réimportez-les.")
        return redirect("liste", module.cle)
    if request.method == "POST" and request.FILES.get("fichier"):
        f = request.FILES["fichier"]
        if not f.name.lower().endswith((".xlsx", ".xlsm")):
            messages.error(request, "Choisissez un fichier Excel (.xlsx).")
            return redirect("importer", module.cle)
        contenu = f.read()
        try:
            resultats, alertes = _analyser(module, contenu, request.user)
        except Exception:
            messages.error(request, "Ce fichier ne peut pas être lu. Enregistrez-le au format Excel (.xlsx) puis réessayez.")
            return redirect("importer", module.cle)
        lot = LotImportation(type_donnees=module.cle, statut="simule", nb_lignes=len(resultats), cree_par=request.user,
                             rapport_erreurs=[{"ligne": r["ligne"], "erreurs": r["erreurs"]} for r in resultats if r["erreurs"]])
        lot.fichier.save(f.name, ContentFile(contenu), save=False)
        lot.save()
        ctx.update({"resultats": resultats, "alertes": alertes, "lot": lot,
                    "nb_ok": sum(1 for r in resultats if not r["erreurs"]),
                    "nb_ko": sum(1 for r in resultats if r["erreurs"])})
    return render(request, "interface/importer.html", ctx)
