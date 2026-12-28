"""Planning des chauffeurs : tours de travail, repos, maladies/absences et remplaçants, générés automatiquement."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from parc.models import Chauffeur, DisponibiliteChauffeur, PlanningChauffeur, Vehicule

JOURS = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"]
MODES_REPOS = [("rotation", "Repos tournant (chacun son jour, pour qu'il y ait toujours du monde)"),
               ("dimanche", "Repos le dimanche pour tous"), ("weekend", "Repos samedi et dimanche pour tous")]
COULEURS = {"travail": "badge-vert", "repos": "badge-bleu", "maladie": "badge-rouge", "conge": "badge-orange",
            "absence": "badge-rouge", "formation": "badge-orange", "suspension": "badge-rouge"}


def chauffeurs_actifs():
    return Chauffeur.objects.exclude(statut="archive").order_by("nom", "prenom")


def vehicules_titulaires():
    """{chauffeur_pk: véhicule} pour les chauffeurs principaux."""
    return {v.chauffeur_principal_id: v for v in
            Vehicule.objects.exclude(statut="archive").exclude(chauffeur_principal=None).order_by("immatriculation")}


def _absences(debut, fin):
    """{(chauffeur_pk, jour): type} à partir des indisponibilités (maladie, congé…)."""
    res = {}
    qs = DisponibiliteChauffeur.objects.filter(debut__date__lte=fin, fin__date__gte=debut)
    for a in qs:
        j, dernier = max(timezone.localtime(a.debut).date(), debut), min(timezone.localtime(a.fin).date(), fin)
        while j <= dernier:
            res[(a.chauffeur_id, j)] = a.type_indisponibilite if a.type_indisponibilite in dict(PlanningChauffeur.STATUTS) else "absence"
            j += timedelta(days=1)
    return res


def _repos(i, jour, mode, nb):
    if mode == "dimanche":
        return jour.weekday() == 6
    if mode == "weekend":
        return jour.weekday() >= 5
    return any((jour.weekday() - (i + k)) % 7 == 0 for k in range(nb))


def remplacer(jour, titulaires=None, compteur=None):
    """Pour un jour : chaque véhicule dont le titulaire ne travaille pas reçoit un remplaçant libre.
    Retourne la liste des véhicules restés sans chauffeur."""
    titulaires = titulaires if titulaires is not None else vehicules_titulaires()
    compteur = compteur if compteur is not None else defaultdict(int)
    lignes = {p.chauffeur_id: p for p in PlanningChauffeur.objects.filter(date=jour).select_related("chauffeur")}
    sans = []
    for c_pk, v in titulaires.items():
        p = lignes.get(c_pk)
        if not p or p.statut == "travail":
            continue
        if any(x.vehicule_id == v.pk and x.statut == "travail" for x in lignes.values()):
            continue  # déjà remplacé (saisie à la main)
        libres = [x for x in lignes.values() if x.statut == "travail" and not x.vehicule_id and x.chauffeur.statut != "suspendu"]
        if not libres:
            sans.append(v)
            continue
        prefere = [x for x in libres if x.chauffeur_id == v.chauffeur_remplacant_id]
        choisi = prefere[0] if prefere else min(libres, key=lambda x: (compteur[x.chauffeur_id], x.chauffeur.nom))
        choisi.vehicule, choisi.remplace_id = v, c_pk
        choisi.save(update_fields=["vehicule", "remplace"])
        compteur[choisi.chauffeur_id] += 1
    return sans


@transaction.atomic
def generer(debut, fin, mode="rotation", nb_repos=1):
    """Crée le planning du début à la fin (les cases modifiées à la main sont gardées)."""
    PlanningChauffeur.objects.filter(date__range=(debut, fin), genere=True).delete()
    manuels = set(PlanningChauffeur.objects.filter(date__range=(debut, fin)).values_list("chauffeur_id", "date"))
    absences, titulaires = _absences(debut, fin), vehicules_titulaires()
    chauffeurs = list(chauffeurs_actifs())
    a_creer, jour = [], debut
    while jour <= fin:
        for i, c in enumerate(chauffeurs):
            if (c.pk, jour) in manuels:
                continue
            if c.statut == "suspendu":
                statut = "suspension"
            elif (c.pk, jour) in absences:
                statut = absences[(c.pk, jour)]
            elif _repos(i, jour, mode, nb_repos):
                statut = "repos"
            else:
                statut = "travail"
            v = titulaires.get(c.pk) if statut == "travail" else None
            a_creer.append(PlanningChauffeur(date=jour, chauffeur=c, statut=statut, vehicule=v, genere=True))
        jour += timedelta(days=1)
    PlanningChauffeur.objects.bulk_create(a_creer)
    compteur, manques, jour = defaultdict(int), [], debut
    while jour <= fin:
        manques += [(jour, v) for v in remplacer(jour, titulaires, compteur)]
        jour += timedelta(days=1)
    return {"jours": (fin - debut).days + 1, "lignes": len(a_creer), "remplacements": sum(compteur.values()), "manques": manques}


def _droit(request, ecrire=False):
    if not request.user.has_perm("parc.change_chauffeur" if ecrire else "parc.view_chauffeur"):
        raise PermissionDenied


def _periode(request):
    try:
        debut = date.fromisoformat(request.GET.get("debut", ""))
    except ValueError:
        aujourd = timezone.localdate()
        debut = aujourd - timedelta(days=aujourd.weekday())
    try:
        nb = max(1, min(int(request.GET.get("jours", 7)), 31))
    except ValueError:
        nb = 7
    return debut, debut + timedelta(days=nb - 1), nb


def _grille(debut, fin):
    jours = [debut + timedelta(days=k) for k in range((fin - debut).days + 1)]
    cases = {(p.chauffeur_id, p.date): p for p in
             PlanningChauffeur.objects.filter(date__range=(debut, fin)).select_related("vehicule", "remplace")}
    rangs = []
    for c in chauffeurs_actifs():
        cellules = [cases.get((c.pk, j)) for j in jours]
        rangs.append({"chauffeur": c, "cellules": list(zip(jours, cellules)),
                      "travail": sum(1 for x in cellules if x and x.statut == "travail"),
                      "repos": sum(1 for x in cellules if x and x.statut == "repos"),
                      "absent": sum(1 for x in cellules if x and x.statut in PlanningChauffeur.ABSENCES)})
    return jours, rangs


def manques_du_jour(jour):
    """Véhicules dont le titulaire est absent et qui n'ont pas de remplaçant ce jour-là."""
    titulaires = vehicules_titulaires()
    lignes = {p.chauffeur_id: p for p in PlanningChauffeur.objects.filter(date=jour)}
    pris = {p.vehicule_id for p in lignes.values() if p.statut == "travail" and p.vehicule_id}
    return [v for c, v in titulaires.items() if c in lignes and lignes[c].statut in PlanningChauffeur.ABSENCES and v.pk not in pris]


@login_required
def page(request):
    _droit(request)
    debut, fin, nb = _periode(request)
    if request.method == "POST":
        _droit(request, ecrire=True)
        mode = request.POST.get("mode", "rotation")
        try:
            nb_repos = max(0, min(int(request.POST.get("nb_repos", 1)), 3))
        except ValueError:
            nb_repos = 1
        r = generer(debut, fin, mode if mode in dict(MODES_REPOS) else "rotation", nb_repos)
        msg = (f"Planning généré du {debut:%d/%m} au {fin:%d/%m/%Y} : {r['remplacements']} remplacement(s) trouvé(s) "
               "automatiquement. Cliquez sur une case pour la changer.")
        messages.success(request, msg)
        for j, v in r["manques"][:8]:
            messages.warning(request, f"{j:%d/%m} : aucun chauffeur libre pour remplacer sur {v.immatriculation}.")
        return redirect(f"/planning-chauffeurs/?debut={debut:%Y-%m-%d}&jours={nb}")
    jours, rangs = _grille(debut, fin)
    aujourd = timezone.localdate()
    return render(request, "interface/planning.html", {
        "debut": debut, "fin": fin, "nb": nb, "jours": [(j, JOURS[j.weekday()]) for j in jours], "rangs": rangs,
        "modes": MODES_REPOS, "precedent": debut - timedelta(days=nb), "suivant": fin + timedelta(days=1),
        "aujourd": aujourd, "manques": manques_du_jour(aujourd), "vide": not any(c for r in rangs for _j, c in r["cellules"]),
        "absents_auj": PlanningChauffeur.objects.filter(date=aujourd, statut__in=PlanningChauffeur.ABSENCES).select_related("chauffeur"),
        "remplacants_auj": PlanningChauffeur.objects.filter(date=aujourd).exclude(remplace=None).select_related("chauffeur", "remplace", "vehicule"),
        "statuts": PlanningChauffeur.STATUTS, "couleurs": COULEURS,
    })


class FormCase(forms.ModelForm):
    class Meta:
        model = PlanningChauffeur
        fields = ["statut", "vehicule", "remplace", "observations"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["vehicule"].queryset = Vehicule.objects.exclude(statut="archive").order_by("immatriculation")
        self.fields["remplace"].queryset = chauffeurs_actifs()
        for f in self.fields.values():
            f.widget.attrs["class"] = "inp"

    def clean(self):
        cd = super().clean()
        if cd.get("statut") != "travail":
            cd["vehicule"], cd["remplace"] = None, None
        return cd


@login_required
def case(request, chauffeur, jour):
    _droit(request, ecrire=True)
    c = get_object_or_404(Chauffeur, pk=chauffeur)
    try:
        j = date.fromisoformat(jour)
    except ValueError:
        raise PermissionDenied
    p = PlanningChauffeur.objects.filter(chauffeur=c, date=j).first() or PlanningChauffeur(chauffeur=c, date=j)
    form = FormCase(request.POST or None, instance=p)
    if request.method == "POST" and form.is_valid():
        p = form.save(commit=False)
        p.genere = False
        if p.vehicule_id:  # un véhicule n'a qu'un chauffeur par jour
            PlanningChauffeur.objects.filter(date=j, vehicule_id=p.vehicule_id).exclude(chauffeur=c).update(vehicule=None, remplace=None)
        p.save()
        texte = f"{c} le {j:%d/%m/%Y} : {p.get_statut_display()}."
        if p.statut != "travail":
            manque = remplacer(j)
            r = PlanningChauffeur.objects.filter(date=j, remplace=c).select_related("chauffeur").first()
            if r:
                texte += f" Remplacé par {r.chauffeur} sur {r.vehicule.immatriculation}."
            elif manque:
                texte += " Aucun chauffeur libre pour le remplacer ce jour-là."
        messages.success(request, texte)
        lundi = j - timedelta(days=j.weekday())
        return redirect(f"/planning-chauffeurs/?debut={lundi:%Y-%m-%d}&jours=7")
    return render(request, "interface/planning_case.html", {"form": form, "c": c, "j": j})


class FormAbsence(forms.Form):
    chauffeur = forms.ModelChoiceField(queryset=Chauffeur.objects.none(), label="Chauffeur")
    type_absence = forms.ChoiceField(label="Raison", choices=DisponibiliteChauffeur.TYPES)
    du = forms.DateField(label="Du", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    au = forms.DateField(label="Au (inclus)", widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))
    motif = forms.CharField(label="Précision (facultatif)", required=False, max_length=255)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["chauffeur"].queryset = chauffeurs_actifs()
        for f in self.fields.values():
            f.widget.attrs["class"] = "inp"

    def clean(self):
        cd = super().clean()
        if cd.get("du") and cd.get("au") and cd["au"] < cd["du"]:
            raise ValidationError("La date de fin doit être après la date de début.")
        if cd.get("du") and cd.get("au") and (cd["au"] - cd["du"]).days > 366:
            raise ValidationError("Une absence ne peut pas dépasser un an.")
        return cd


@login_required
def absence(request):
    """Déclarer qu'un chauffeur est malade (ou en congé, absent…) : le planning trouve tout seul un remplaçant."""
    _droit(request, ecrire=True)
    initial = {"du": timezone.localdate(), "au": timezone.localdate(), "type_absence": "maladie"}
    if request.GET.get("chauffeur", "").isdigit():
        initial["chauffeur"] = request.GET["chauffeur"]
    form = FormAbsence(request.POST or None, initial=initial)
    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data
        tz = timezone.get_current_timezone()
        DisponibiliteChauffeur.objects.create(
            chauffeur=cd["chauffeur"], type_indisponibilite=cd["type_absence"], motif=cd["motif"],
            debut=timezone.make_aware(datetime.combine(cd["du"], time(0, 0)), tz),
            fin=timezone.make_aware(datetime.combine(cd["au"], time(23, 59)), tz))
        statut = cd["type_absence"] if cd["type_absence"] in dict(PlanningChauffeur.STATUTS) else "absence"
        j, trouves, manques = cd["du"], [], []
        while j <= cd["au"]:
            if not PlanningChauffeur.objects.filter(date=j).exclude(chauffeur=cd["chauffeur"]).exists():
                generer(j, j)  # aucun planning ce jour-là : on le crée (il tient compte de l'absence)
            p, _ = PlanningChauffeur.objects.get_or_create(chauffeur=cd["chauffeur"], date=j)
            p.statut, p.vehicule, p.remplace = statut, None, None
            p.save()
            manques += [(j, v) for v in remplacer(j)]
            r = PlanningChauffeur.objects.filter(date=j, remplace=cd["chauffeur"]).select_related("chauffeur", "vehicule").first()
            if r:
                trouves.append(f"{j:%d/%m} : {r.chauffeur} sur {r.vehicule.immatriculation}")
            j += timedelta(days=1)
        nom = dict(DisponibiliteChauffeur.TYPES)[cd["type_absence"]].lower()
        messages.success(request, f"{cd['chauffeur']} : {nom} du {cd['du']:%d/%m} au {cd['au']:%d/%m/%Y} enregistré(e)."
                         + (" Remplaçant(s) : " + " ; ".join(trouves) + "." if trouves else ""))
        for jj, v in manques[:8]:
            messages.warning(request, f"{jj:%d/%m} : aucun chauffeur libre pour remplacer sur {v.immatriculation}.")
        from core.models import Notification
        from django.contrib.auth.models import User

        admins = User.objects.filter(Q(is_superuser=True) | Q(groups__name__in=["Administrateur", "Gestionnaire du parc"]),
                                     is_active=True).exclude(pk=request.user.pk).distinct()
        Notification.envoyer(admins, f"{cd['chauffeur']} : {nom} du {cd['du']:%d/%m} au {cd['au']:%d/%m}",
                             " ; ".join(trouves) or "Vérifiez les remplaçants dans le planning.", priorite="attention",
                             lien=f"/planning-chauffeurs/?debut={cd['du'] - timedelta(days=cd['du'].weekday()):%Y-%m-%d}&jours=7",
                             categorie="planning")
        lundi = cd["du"] - timedelta(days=cd["du"].weekday())
        return redirect(f"/planning-chauffeurs/?debut={lundi:%Y-%m-%d}&jours=7")
    return render(request, "interface/planning_absence.html", {"form": form})


@login_required
def excel(request):
    _droit(request)
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    debut, fin, _nb = _periode(request)
    jours, rangs = _grille(debut, fin)
    wb = Workbook()
    ws = wb.active
    ws.title = "PLANNING CHAUFFEURS"
    ws.append([f"PLANNING DES CHAUFFEURS du {debut:%d/%m/%Y} au {fin:%d/%m/%Y}"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append(["Chauffeur"] + [f"{JOURS[j.weekday()]} {j:%d/%m}" for j in jours] + ["Travail", "Repos", "Absent"])
    for cell in ws[2]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1E3A8A")
    teintes = {"travail": "DCFCE7", "repos": "DBEAFE", "maladie": "FEE2E2", "conge": "FEF3C7", "absence": "FEE2E2",
               "formation": "FEF3C7", "suspension": "FEE2E2"}
    for r in rangs:
        ligne = [str(r["chauffeur"])]
        for _j, p in r["cellules"]:
            if not p:
                ligne.append("")
                continue
            t = p.get_statut_display()
            if p.vehicule_id:
                t += f" · {p.vehicule.immatriculation}"
            if p.remplace_id:
                t += f" (remplace {p.remplace})"
            ligne.append(t)
        ws.append(ligne + [r["travail"], r["repos"], r["absent"]])
        for k, (_j, p) in enumerate(r["cellules"], start=2):
            if p:
                ws.cell(ws.max_row, k).fill = PatternFill("solid", fgColor=teintes.get(p.statut, "FFFFFF"))
    ws.column_dimensions["A"].width = 26
    for k in range(2, len(jours) + 2):
        ws.column_dimensions[ws.cell(2, k).column_letter].width = 22
    for row in ws.iter_rows(min_row=3):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    rep = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    rep["Content-Disposition"] = f'attachment; filename="planning-chauffeurs-{debut:%Y-%m-%d}.xlsx"'
    wb.save(rep)
    return rep
