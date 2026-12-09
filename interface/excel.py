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

from .champs import CREABLES
from .outils import formulaire, styliser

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
    if "/" in t and not t.startswith("/"):
        for morceau in [m.strip() for m in t.split("/")][::-1]:
            o = _trouver_objet(Model, morceau) if morceau and "/" not in morceau else None
            if o:
                return o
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
    mots = set(nt.split())
    candidats = [o for o in Model.objects.all()[:5000]
                 if getattr(o, "sigle", None) and _norm(o.sigle) in mots]  # « Chauffeur MMT » → société MMT
    if len(candidats) == 1:
        return candidats[0]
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
        if not o and f.related_model._meta.label in CREABLES:
            return " ".join(str(v).split()), None  # nouvelle valeur : créée à l'importation (ex. « Mini bus »)
        return (o.pk, None) if o else (None, f"« {v} » introuvable dans {f.related_model._meta.verbose_name_plural}")
    if f.choices:
        nv = _norm(v)
        for k, l in f.choices:
            nl = _norm(l)
            dedans = nl[nl.find("(") + 1:nl.find(")")] if "(" in nl and ")" in nl else None
            if nv in (_norm(k), nl, dedans):
                return k, None
        for k, l in f.choices:  # « Concessionnaire » pour « Concessionnaire / garage », « GPS » pour « GPS / géolocalisation »
            if len(nv) >= 3 and (_norm(l).startswith(nv) or nv in _norm(l).split(" / ")[0]):
                return k, None
        mots_v = {m for m in nv.split() if len(m) >= 5}
        communs = [k for k, l in f.choices if mots_v & {m for m in _norm(l).split() if len(m) >= 5}]
        if len(communs) == 1:  # « IMPORTATION PIECES » → « Vente ou importation de pièces »
            return communs[0], None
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


SYNONYMES = {  # noms de colonnes utilisés dans les fichiers du terrain (normalisés)
    "vehicules": {"modele": ["vehicules", "vehicule", "modele", "nom du vehicule"], "societe": ["vehicule a la charge de", "societe",
                  "proprietaire", "societe proprietaire"], "statut": ["etat du vehicule", "etat"], "observations": ["note", "notes"],
                  "immatriculation": ["immatriculation", "immat"]},
    "chauffeurs": {"fonction": ["fonction", "poste", "role"], "telephone": ["contact", "tel", "telephone"], "societe": ["societe", "employeur"], "nom": ["nom", "nom et prenom"]},
    "cartes": {"numero": ["numero carte", "n carte", "numero de carte", "carte"], "vehicule": ["immatriculation", "vehicule"],
               "porteur": ["porteur"], "solde_initial": ["solde", "solde restante", "solde actuel"],
               "montant_recharge_habituel": ["montant de rechargement", "montant recharge", "rechargement"]},
    "prestataires": {"nom": ["nom du prestataire", "nom du prestataire", "prestataire", "nom"], "type_prestation": ["type de prestation"],
                     "contacts": ["nom et contact", "contact", "contacts"], "lieu": ["lieu", "adresse"]},
    "assurances": {"vehicule": ["immatriculation", "vehicule"], "date_expiration": ["echeance", "date d echeance", "expiration",
                   "date de renouvellement"], "compagnie": ["assureur", "compagnie"]},
    "visites": {"vehicule": ["immatriculation", "vehicule"]},
    "entretiens": {"vehicule": ["immatriculation", "vehicule"], "garage": ["garage", "fournisseur", "prestataire"],
                   "description": ["travail effectue", "travaux", "description"], "kilometrage": ["kilometrage", "km"]},
}
ORDRE_IMPORT = ["societes", "prestataires", "categories-vehicule", "departements", "vehicules", "chauffeurs", "cartes",
                "assurances", "visites", "entretiens"]
CONTEXTE_TEXTE = {"fournisseur": ("TOTAL", "JOVENA", "GALANA", "SHELL", "VIVO"), "compagnie": ("SANLAM", "ARO", "NY HAVANA", "ALLIANZ")}


def _cibles(module, nom, f):
    return {_norm(nom), _norm(f.verbose_name), *[_norm(x) for x in SYNONYMES.get(module.cle, {}).get(nom, [])]}


TITRES_INTERDITS = {"code", "code pin", "pin", "code secret", "mot de passe", "password", "code carte"}


def _mapper(module, titres):
    """Colonne Excel → champ du formulaire, d'après les titres (et leurs synonymes).
    Une colonne « Code » n'est jamais lue : dans les fichiers terrain, c'est le code secret des cartes."""
    index = {}
    for nom, c, f in _champs_import(module):
        cibles = _cibles(module, nom, f)
        for i, t in enumerate(titres):
            if t not in (None, "") and _norm(t) in cibles and _norm(t) not in TITRES_INTERDITS and i not in index.values():
                index[nom] = i
                break
    return index


def _lire_feuille(ws):
    """Valeurs de la feuille, cellules fusionnées recopiées (ex. « MMT » sur plusieurs lignes)."""
    grille = [list(r) for r in ws.iter_rows(values_only=True)]
    for plage in getattr(ws, "merged_cells", None).ranges if hasattr(ws, "merged_cells") else []:
        v = ws.cell(plage.min_row, plage.min_col).value
        for r in range(plage.min_row, plage.max_row + 1):
            for c in range(plage.min_col, plage.max_col + 1):
                if r - 1 < len(grille) and c - 1 < len(grille[r - 1]):
                    grille[r - 1][c - 1] = v
    return grille


def _ligne_entete(module, grille):
    """La ligne de titres n'est pas toujours la 1re : on cherche dans les 15 premières."""
    meilleure, score = 0, -1
    for i, ligne in enumerate(grille[:15]):
        n = len(_mapper(module, ligne))
        if n > score:
            meilleure, score = i, n
    return meilleure, score


def _contexte(module, champs, index, titre_feuille, grille, entete):
    """Valeurs déduites du nom de la feuille ou des lignes au-dessus des titres (ex. « Carburant TOTAL IMM »)."""
    from core.models import Prestataire, Societe

    texte = " ".join([titre_feuille] + [str(v) for l in grille[:entete] for v in l if v not in (None, "")])
    mots = set(_norm(texte).replace("-", " ").replace("/", " ").split())
    deduit = {}
    for nom, c, f in champs:
        if nom in index:
            continue
        if f.is_relation and f.related_model is Societe:
            section = next((s for s in (_societe_de_section(l) for l in grille[:entete][::-1]) if s), None)
            trouves = [s for s in Societe.objects.all() if _norm(s.sigle) in mots]
            if section:
                deduit[nom] = section.pk
            elif len(trouves) == 1:
                deduit[nom] = trouves[0].pk
        elif nom in CONTEXTE_TEXTE:
            noms = list(CONTEXTE_TEXTE[nom]) + list(Prestataire.objects.values_list("nom", flat=True))
            for n in noms:
                if _norm(n) in mots or (" " in n and _norm(n) in _norm(texte)):
                    deduit[nom] = n
                    break
    return deduit


def _societe_de_section(valeurs):
    """Ligne-titre d'un tableau (« INSTITUT MEDICAL DE MADAGASCAR », « AROVY ») → la société correspondante."""
    from core.models import Societe

    pleines = [v for v in valeurs if v not in (None, "")]
    if len(set(map(str, pleines))) != 1:
        return None
    t = _norm(pleines[0])
    for s in Societe.objects.all():
        if t in (_norm(s.nom), _norm(s.sigle), _norm(str(s))) or _norm(s.nom).startswith(t) or t.startswith(_norm(s.nom)):
            return s
    return None


def _valider(module, grille, entete, index, user, deduit=None):
    champs = _champs_import(module)
    Form = formulaire(module)
    resultats = []
    titres = [_norm(t) for t in grille[entete]]
    champ_societe = next((nom for nom, c, f in champs if f.is_relation and f.related_model._meta.label == "core.Societe"
                          and nom not in index), None)
    societe_section = None
    for n, valeurs in enumerate(grille[entete + 1:], start=entete + 2):
        if len(resultats) >= MAX_LIGNES:
            break
        s = _societe_de_section(valeurs)
        if s:
            societe_section = s
            continue
        if sum(1 for i in index.values() if i < len(valeurs) and _norm(valeurs[i]) == titres[i]) >= 2:
            continue  # titres répétés au début d'un nouveau tableau
        remplies = [valeurs[i] for i in index.values() if i < len(valeurs) and valeurs[i] not in (None, "")]
        if len(remplies) < min(2, len(index)):
            continue  # ligne vide, titre de section ou total
        if any(_norm(v).startswith(("total", "sous total")) and (":" in v or any(ch.isdigit() for ch in v))
               for v in valeurs if isinstance(v, str)):
            continue  # ligne de total (« TOTAL CHAUFFEURS: », « Total : 12 ») — pas le prestataire « TOTAL »
        donnees, erreurs, notes = dict(deduit or {}), [], []
        if champ_societe and societe_section:
            donnees[champ_societe] = societe_section.pk
        for nom, c, f in champs:
            if nom in index:
                v = valeurs[index[nom]] if index[nom] < len(valeurs) else None
                val, err = _convertir(f, v)
                if err and f.is_relation and not f.many_to_many and (f.null or f.blank) and not c.required:
                    notes.append(f"{_libelle(f)} : {err} — laissé vide, à compléter")
                elif err:
                    erreurs.append(f"{_libelle(f)} : {err}")
                elif f.many_to_many:
                    donnees[nom] = val
                elif val != "":
                    donnees[nom] = val
            elif nom in ("demandeur", "evaluateur", "responsable", "responsable_suivi"):
                donnees[nom] = user.pk
            if nom not in donnees and isinstance(f, models.BooleanField) and f.has_default() and f.get_default() is True:
                donnees[nom] = True  # case absente du fichier : « actif » reste coché (sinon tout serait importé désactivé)
            if nom not in donnees and f.has_default() and not isinstance(f, models.BooleanField) and not f.many_to_many:
                d = f.get_default()
                if d not in (None, ""):
                    donnees[nom] = d.pk if isinstance(d, models.Model) else d
        if not erreurs:
            with transaction.atomic():  # vérification seulement : rien ne reste en base (même les nouvelles valeurs)
                form = styliser(Form(data=_querydict(donnees)))
                if not form.is_valid():
                    for champ, errs in form.errors.items():
                        lib = _libelle(module.model._meta.get_field(champ)) if champ != "__all__" else "Ligne"
                        erreurs += [f"{lib} : {e}" for e in errs]
                else:
                    from .champs import creations
                    notes += [m.split(" créé")[0] + " sera créé" for m in creations(form)]
                transaction.set_rollback(True)
        resultats.append({"ligne": n, "donnees": donnees, "erreurs": erreurs, "notes": notes,
                          "apercu": " · ".join(str(valeurs[i]) for i in list(index.values())[:3]
                                               if i < len(valeurs) and valeurs[i] not in (None, ""))})
    return resultats


def _fusionner_doublons(module, resultats):
    """Plusieurs lignes pour le même élément (cellule fusionnée, un contact par ligne) → une seule ligne, textes réunis."""
    uniques = [f.name for f in module.model._meta.concrete_fields if f.unique and not f.primary_key]
    vus, sortie = {}, []
    for r in resultats:
        cle = next(((u, str(r["donnees"][u]).strip().lower()) for u in uniques if r["donnees"].get(u) not in (None, "")), None)
        if cle and cle in vus and not r["erreurs"]:
            premier = vus[cle]
            for k, v in r["donnees"].items():
                f = module.model._meta.get_field(k)
                if isinstance(f, models.TextField) and v and str(v) not in str(premier["donnees"].get(k, "")):
                    premier["donnees"][k] = (str(premier["donnees"].get(k, "")) + "\n" + str(v)).strip()
                elif v not in (None, "") and premier["donnees"].get(k) in (None, ""):
                    premier["donnees"][k] = v
            continue
        if cle:
            vus[cle] = r
        sortie.append(r)
    return sortie


def _analyser(module, contenu, user, feuille=None):
    """Lit une feuille et valide chaque ligne avec le formulaire du module. Ne sauvegarde rien."""
    wb = load_workbook(io.BytesIO(contenu), data_only=True)
    ws = wb[feuille] if feuille else wb.worksheets[0]
    grille = _lire_feuille(ws)
    if not grille:
        return [], ["Le fichier est vide."]
    entete, _score = _ligne_entete(module, grille)
    index = _mapper(module, grille[entete])
    if not index:
        return [], ["Aucune colonne reconnue : utilisez le modèle Excel téléchargé depuis cette page."]
    champs = _champs_import(module)
    deduit = _contexte(module, champs, index, ws.title, grille, entete)
    manquantes = [_libelle(f) for nom, c, f in champs if c.required and nom not in index and nom not in deduit
                  and not f.has_default() and nom not in ("demandeur", "evaluateur", "responsable", "responsable_suivi")]
    alertes = [f"Colonnes obligatoires absentes : {', '.join(manquantes)}"] if manquantes else []
    return _fusionner_doublons(module, _valider(module, grille, entete, index, user, deduit)), alertes


def _depuis_pdf(contenu):
    from .pdf import pdf_vers_classeur

    return pdf_vers_classeur(contenu)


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
            form = styliser(Form(data=_querydict(r["donnees"])))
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
        if not f.name.lower().endswith((".xlsx", ".xlsm", ".pdf")):
            messages.error(request, "Choisissez un fichier Excel (.xlsx) ou PDF.")
            return redirect("importer", module.cle)
        contenu = f.read()
        try:
            if f.name.lower().endswith(".pdf"):
                contenu = _depuis_pdf(contenu)
                resultats, alertes = [], []
                for nom_feuille in load_workbook(io.BytesIO(contenu), read_only=True).sheetnames:
                    res, al = _analyser(module, contenu, request.user, nom_feuille)
                    if res:
                        resultats += res
                        alertes += [a for a in al if a not in alertes]
                if not resultats:
                    alertes = ["Aucun tableau de ce PDF ne correspond à cette liste : vérifiez les titres des colonnes."]
                f.name = f.name[:-4] + ".xlsx"
            else:
                resultats, alertes = _analyser(module, contenu, request.user)
        except Exception:
            messages.error(request, "Ce fichier ne peut pas être lu. Excel : enregistrez-le en .xlsx. PDF : il doit contenir un vrai "
                                    "tableau (créé depuis Excel/Word), pas une photo scannée.")
            return redirect("importer", module.cle)
        lot = LotImportation(type_donnees=module.cle, statut="simule", nb_lignes=len(resultats), cree_par=request.user,
                             rapport_erreurs=[{"ligne": r["ligne"], "erreurs": r["erreurs"]} for r in resultats if r["erreurs"]])
        lot.fichier.save(f.name, ContentFile(contenu), save=False)
        lot.save()
        ctx.update({"resultats": resultats, "alertes": alertes, "lot": lot,
                    "nb_ok": sum(1 for r in resultats if not r["erreurs"]),
                    "nb_ko": sum(1 for r in resultats if r["erreurs"])})
    return render(request, "interface/importer.html", ctx)


# --------------------------------------------------------------------------- centre (menu de gauche)
def _modules_importables(user):
    from .registre import MODULES

    return [m for m in MODULES if not m.lecture_seule and user.has_perm(m.perm("add"))]


def _detecter(user, grille):
    """Quel module correspond le mieux à cette feuille ? (nombre de colonnes reconnues)"""
    meilleur, score, entete = None, 2, 0  # au moins 3 colonnes reconnues
    for m in _modules_importables(user):
        ligne, n = _ligne_entete(m, grille)
        if n > score or (n == score and meilleur and ORDRE_IMPORT.count(m.cle) > ORDRE_IMPORT.count(meilleur.cle)):
            meilleur, score, entete = m, n, ligne
    return meilleur, entete


def _analyser_classeur(contenu, user, choix=None):
    from .registre import PAR_CLE

    wb = load_workbook(io.BytesIO(contenu), data_only=True)
    feuilles = []
    for ws in wb.worksheets:
        grille = _lire_feuille(ws)
        if not any(any(v not in (None, "") for v in l) for l in grille):
            continue
        cle = (choix or {}).get(ws.title)
        if cle == "":
            feuilles.append({"nom": ws.title, "module": None, "ignoree": True})
            continue
        module = PAR_CLE.get(cle) if cle else None
        if module is None:
            module, _e = _detecter(user, grille)
        if module is None:
            feuilles.append({"nom": ws.title, "module": None, "ignoree": False, "colonnes": [],
                             "alertes": ["Contenu non reconnu : choisissez le type de données ou ignorez la feuille."]})
            continue
        entete, _s = _ligne_entete(module, grille)
        index = _mapper(module, grille[entete])
        champs = _champs_import(module)
        deduit = _contexte(module, champs, index, ws.title, grille, entete)
        resultats = _fusionner_doublons(module, _valider(module, grille, entete, index, user, deduit))
        manquantes = [_libelle(f) for nom, c, f in champs if c.required and nom not in index and nom not in deduit
                      and not f.has_default() and nom not in ("demandeur", "evaluateur", "responsable", "responsable_suivi")]
        libelles = {nom: _libelle(f) for nom, c, f in champs}
        feuilles.append({
            "nom": ws.title, "module": module, "ignoree": False, "ligne_titres": entete + 1, "resultats": resultats,
            "colonnes": [f"« {grille[entete][i]} » → {libelles[n]}" for n, i in index.items()],
            "deduit": [f"{libelles[n]} = {v if not isinstance(v, int) else module.model._meta.get_field(n).related_model.objects.get(pk=v)}"
                       for n, v in deduit.items()],
            "alertes": [f"Colonnes obligatoires absentes du fichier : {', '.join(manquantes)}"] if manquantes else [],
            "nb_ok": sum(1 for r in resultats if not r["erreurs"]), "nb_ko": sum(1 for r in resultats if r["erreurs"]),
            "erreurs": [r for r in resultats if r["erreurs"]][:8],
            "notes": [r for r in resultats if r.get("notes") and not r["erreurs"]],
        })
    feuilles.sort(key=lambda f: ORDRE_IMPORT.index(f["module"].cle) if f.get("module") and f["module"].cle in ORDRE_IMPORT else 99)
    return feuilles


@login_required
def centre(request):
    from .registre import MODULES

    exportables = [m for m in MODULES if request.user.has_perm(m.perm("view"))]
    importables = _modules_importables(request.user)
    if not exportables:
        raise PermissionDenied
    ctx = {"titre": "Import / Export Excel et PDF", "importables": importables, "exportables": exportables}
    if request.method == "POST":
        etape = request.POST.get("etape")
        if request.FILES.get("fichier"):
            f = request.FILES["fichier"]
            if not f.name.lower().endswith((".xlsx", ".xlsm", ".pdf")):
                messages.error(request, "Choisissez un fichier Excel (.xlsx) ou PDF.")
                return redirect("import_export")
            contenu = f.read()
            if f.name.lower().endswith(".pdf"):
                try:
                    contenu = _depuis_pdf(contenu)
                except Exception:
                    messages.error(request, "Aucun tableau lisible dans ce PDF. Un PDF scanné (photo) ne peut pas être lu : "
                                            "utilisez le fichier Excel d'origine ou un PDF créé depuis Excel/Word.")
                    return redirect("import_export")
                f.name = f.name[:-4] + ".xlsx"
            lot = LotImportation(type_donnees="classeur", statut="simule", cree_par=request.user)
            lot.fichier.save(f.name, ContentFile(contenu), save=False)
            lot.save()
        else:
            lot = get_object_or_404(LotImportation, pk=request.POST.get("lot"), cree_par=request.user, statut="simule")
            contenu = lot.fichier.read()
        choix = {k[6:]: v for k, v in request.POST.items() if k.startswith("choix:")} or None
        try:
            feuilles = _analyser_classeur(contenu, request.user, choix)
        except Exception:
            messages.error(request, "Ce fichier ne peut pas être lu. Enregistrez-le au format Excel (.xlsx) puis réessayez.")
            return redirect("import_export")
        if etape == "importer":
            total, details = 0, []
            for fe in feuilles:
                if fe.get("ignoree") or not fe.get("module") or request.POST.get(f"importer:{fe['nom']}") != "1":
                    continue
                module, Form, n, refus = fe["module"], formulaire(fe["module"]), 0, 0
                for r in fe["resultats"]:
                    if r["erreurs"]:
                        continue
                    form = styliser(Form(data=_querydict(r["donnees"])))
                    try:
                        with transaction.atomic():
                            if form.is_valid():
                                obj = form.save(commit=False)
                                if hasattr(obj, "cree_par_id"):
                                    obj.cree_par = request.user
                                obj.save()
                                form.save_m2m()
                                n += 1
                            else:
                                refus += 1
                    except Exception:
                        refus += 1
                total += n
                details.append(f"{n} {module.titre.lower()} (feuille « {fe['nom']} »)"
                               + (f", {refus} déjà présent(s) ou refusé(s)" if refus else ""))
            lot.statut, lot.nb_importees, lot.confirme_par = "importe", total, request.user
            lot.correspondances = {fe["nom"]: (fe["module"].cle if fe.get("module") else "") for fe in feuilles}
            lot.save()
            JournalActivite.ecrire("importation", lot, request.user, module="import", motif="; ".join(details))
            messages.success(request, f"Importation terminée : {', '.join(details) if details else 'aucune ligne'}.")
            return redirect("import_export")
        ctx.update({"feuilles": feuilles, "lot": lot})
    return render(request, "interface/import_export.html", ctx)


@login_required
def tout_exporter(request):
    from .registre import MODULES

    wb = Workbook()
    wb.remove(wb.active)
    noms = set()
    for m in MODULES:
        if m.reference or not request.user.has_perm(m.perm("view")):
            continue
        champs = _champs_export(m.model)
        titre = str(m.titre)[:31]
        while titre in noms:
            titre = titre[:29] + "_" + str(len(noms))
        noms.add(titre)
        ws = wb.create_sheet(titre)
        _mettre_en_forme(ws, [_libelle(f) for f in champs])
        qs = m.model.objects.all()
        if m.filtre_defaut:
            qs = qs.filter(**m.filtre_defaut)
        for obj in qs[:20000]:
            ws.append([_cellule(obj, f) for f in champs])
        ws.auto_filter.ref = ws.dimensions
    JournalActivite.ecrire("exportation", None, request.user, module="export", motif="Export complet Excel")
    flux = io.BytesIO()
    wb.save(flux)
    r = HttpResponse(flux.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    r["Content-Disposition"] = f'attachment; filename="fleet-manager-export-complet-{timezone.localdate():%Y-%m-%d}.xlsx"'
    return r
