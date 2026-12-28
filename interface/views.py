"""Vues de la nouvelle interface Fleet Manager Pro."""
from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import ProtectedError, Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from core.models import Entreprise, JournalActivite, Notification

from . import actions as actions_metier
from .assistant import QUESTIONS
from .outils import formulaire, jeux_de_lignes, libelle_champ, styliser, valeur
from .registre import MODULES, PAR_CLE
from .tableau import donnees

User = get_user_model()


def _module(cle, request, perm="view"):
    module = PAR_CLE.get(cle)
    if not module:
        raise Http404
    if not request.user.has_perm(module.perm(perm)):
        raise PermissionDenied
    return module


def _messages_erreur(request, e):
    textes = e.messages if hasattr(e, "messages") else [str(e)]
    for t in textes:
        messages.error(request, t)


@login_required
def tableau_de_bord(request):
    return render(request, "interface/tableau_de_bord.html", {"d": donnees(request.user), "titre": "Tableau de bord"})


def filtrer_liste(request, module):
    """Requête de la liste avec recherche et filtres (partagée avec l'export Excel)."""
    model = module.model
    qs = model.objects.all()
    if module.filtre_defaut:
        qs = qs.filter(**module.filtre_defaut)
    if module.tri:
        qs = qs.order_by(*module.tri)
    from . import engins

    qs = engins.filtrer(qs, module, engins.engin_demande(request))
    if module.cle == "demandes" and not _voit_toutes_demandes(request.user):
        qs = qs.filter(demandeur=request.user)
    q = request.GET.get("q", "").strip()
    if q and module.recherche:
        cond = Q()
        for champ in module.recherche:
            cond |= Q(**{f"{champ}__icontains": q})
        qs = qs.filter(cond)
    filtres = []
    for nom in module.filtres:
        f = model._meta.get_field(nom)
        choix = list(f.choices) if f.choices else (
            [("1", "Oui"), ("0", "Non")] if f.get_internal_type() == "BooleanField"
            else [(o.pk, str(o)) for o in f.related_model.objects.all()[:200]] if f.is_relation else [])
        val = request.GET.get(nom, "")
        if val:
            if f.get_internal_type() == "BooleanField":
                qs = qs.filter(**{nom: val == "1"})
            else:
                qs = qs.filter(**{nom: val})
        filtres.append({"nom": nom, "libelle": libelle_champ(model, nom), "choix": [(str(k), v) for k, v in choix], "val": val})
    rel = [c for c in module.colonnes if model._meta.get_field(c).is_relation] if module.colonnes else []
    if rel:
        qs = qs.select_related(*rel)
    if not qs.ordered:
        qs = qs.order_by("-pk")
    return qs, q, filtres


@login_required
def liste(request, cle):
    module = _module(cle, request)
    model = module.model
    qs, q, filtres = filtrer_liste(request, module)
    total = qs.count()
    page = Paginator(qs, 25).get_page(request.GET.get("page"))
    lignes = [{"pk": o.pk, "cellules": [valeur(o, c) for c in module.colonnes]} for o in page]
    from django.http import QueryDict
    params = QueryDict(mutable=True)
    for k in ["q", "engin"] + list(module.filtres):
        if request.GET.get(k):
            params[k] = request.GET[k]
    from . import engins

    engin = engins.engin_demande(request)
    choix_engins = None
    if engins.a_le_choix(module):
        base = params.copy()
        base.pop("engin", None)
        base.pop("page", None)
        choix_engins = []
        for cle_e, (lib, ic) in [("", ("Tous", "layers"))] + list(engins.ENGINS.items()):
            p = base.copy()
            if cle_e:
                p["engin"] = cle_e
            choix_engins.append({"libelle": lib, "icone": ic, "url": "?" + p.urlencode(), "actif": cle_e == engin})
    a_encaisser = None
    if module.cle == "paiements" and request.user.has_perm("finances.add_paiement"):
        from .caisse import factures_a_encaisser

        a_encaisser = factures_a_encaisser()
    return render(request, "interface/liste.html", {
        "choix_engins": choix_engins, "engin": engin, "a_encaisser": a_encaisser,
        "module": module, "titre": module.titre, "lignes": lignes, "page": page, "total": total, "q": q,
        "entetes": [libelle_champ(model, c) for c in module.colonnes], "filtres": filtres,
        "params": params.urlencode(), "peut_ajouter": not module.lecture_seule and request.user.has_perm(module.perm("add")),
    })


META = ("cree_le", "modifie_le", "cree_par")


def _champs_affiches(obj):
    res, fin = [], []
    for f in obj._meta.get_fields():
        if f.auto_created and not f.concrete:
            continue
        if f.many_to_many:
            vals = ", ".join(str(x) for x in getattr(obj, f.name).all()) or "—"
            res.append((f.verbose_name.capitalize(), vals))
            continue
        if not f.concrete or f.name in ("id",):
            continue
        cible = fin if f.name in META else res
        if f.name == "cree_par" and not obj.cree_par_id:
            continue
        cible.append((f.verbose_name.capitalize(), valeur(obj, f.name)))
    return res + fin


@login_required
def fiche(request, cle, pk):
    module = _module(cle, request)
    obj = get_object_or_404(module.model, pk=pk)
    if cle == "demandes" and obj.demandeur_id != request.user.pk and not _voit_toutes_demandes(request.user):
        raise PermissionDenied
    actions = [a for nom in module.actions if (a := actions_metier.ACTIONS[nom]).visible(obj) and request.user.has_perm(a.perm)]
    lignes = []
    from django.apps import apps
    for modele, fk, champs in module.lignes:
        L = apps.get_model(modele)
        objets = L.objects.filter(**{fk: obj})
        lignes.append({"titre": L._meta.verbose_name_plural.capitalize(),
                       "entetes": [libelle_champ(L, c) for c in champs] + (["Montant"] if hasattr(L, "montant") else []),
                       "rangs": [[valeur(o, c) for c in champs] + ([valeur(o, "montant")] if hasattr(L, "montant") else []) for o in objets]})
    historique = JournalActivite.objects.filter(type_objet__model=module.model._meta.model_name,
                                                type_objet__app_label=module.model._meta.app_label,
                                                id_objet=str(obj.pk)).select_related("utilisateur")[:10]
    modifiable = est_modifiable(module, obj, request.user)
    return render(request, "interface/fiche.html", {
        "module": module, "obj": obj, "titre": str(obj), "champs": _champs_affiches(obj), "actions": actions,
        "lignes": lignes, "historique": historique, "modifiable": modifiable,
        "anomalies": getattr(obj, "anomalies", None),
        "avertissements": obj.avertissements() if hasattr(obj, "avertissements") else None,
        "supprimable": modifiable and request.user.has_perm(module.perm("delete")),
        "course": _etat_course(module, obj, request.user),
    })


def _resume_erreurs(form, jeux=()):
    """Phrase claire qui dit quel champ pose problème et pourquoi (affichée en haut de l'écran)."""
    lignes = []
    for nom, erreurs in form.errors.items():
        libelle = form.fields[nom].label if nom in form.fields else ""
        for e in erreurs:
            lignes.append(f"{libelle[:1].upper() + libelle[1:]} : {e}" if libelle else str(e))
    for titre, fs in jeux:
        for i, err in enumerate(getattr(fs, "errors", []) or []):
            for nom, erreurs in err.items():
                lignes += [f"{titre}, ligne {i + 1} : {e}" for e in erreurs]
        lignes += [f"{titre} : {e}" for e in fs.non_form_errors()]
    if not lignes:
        return "Le formulaire contient des erreurs : vérifiez les champs en rouge."
    reste = len(lignes) - 2
    return " · ".join(lignes[:2]) + (f" (et {reste} autre{'s' if reste > 1 else ''} erreur{'s' if reste > 1 else ''} en rouge)" if reste > 0 else "")


def _voit_toutes_demandes(user):
    """Un simple demandeur ne voit que ses propres demandes ; les responsables voient tout."""
    return user.is_superuser or user.has_perm("deplacements.approuver_demandedeplacement") or user.has_perm("deplacements.add_deplacement")


def _etat_course(module, obj, user=None):
    if module.cle != "demandes":
        return None
    from .course import etat_course

    # Demandes créées avant la facturation automatique : la facture brouillon se crée à l'ouverture
    if user and user.has_perm("finances.add_facture") and obj.statut not in ("annulee", "refusee", "brouillon"):
        if not obj.factures.exclude(statut="annulee").exists():
            dep = getattr(obj, "deplacement", None)
            try:
                if dep is not None and dep.cout is not None:
                    actions_metier.facturer_course(obj, user)
                else:
                    actions_metier.facture_estimee(obj, user)
            except ValidationError:
                pass
    return etat_course(obj)


def _facture_auto(request, obj):
    """Au retour d'une course, la facture se prépare toute seule (brouillon à vérifier puis valider)."""
    from core.models import Parametre
    from deplacements.models import Deplacement

    if not isinstance(obj, Deplacement) or obj.statut not in ("retour", "valide") or not obj.demande_id:
        return None
    if not Parametre.get("facturation_automatique", True) or not request.user.has_perm("finances.add_facture"):
        return None
    d = obj.demande
    if d.factures.exclude(statut__in=["annulee", "brouillon"]).exists():
        return None
    deja = d.factures.filter(statut="brouillon").exists()
    try:
        f = actions_metier.facturer_course(d, request.user)
    except ValidationError as e:
        messages.warning(request, "Facture automatique pas encore faite : " + " ".join(e.messages))
        return None
    messages.success(request, f"Facture {'mise à jour avec les km réels' if deja else 'préparée automatiquement'} pour la course {d.numero} ({f.total:,.0f} Ar) : "
                              "vérifiez-la puis cliquez sur « Valider et numéroter ».".replace(",", " "))
    return f


@login_required
@require_POST
def factures_automatiques(request):
    """Prépare d'un coup les factures de toutes les courses terminées qui n'en ont pas encore."""
    from deplacements.models import DemandeDeplacement

    if not request.user.has_perm("finances.add_facture"):
        raise PermissionDenied
    faites, attente = [], []
    demandes = DemandeDeplacement.objects.filter(statut__in=["retour", "validee"], deplacement__cout__isnull=False)
    for d in demandes.distinct():
        if d.factures.exclude(statut="annulee").exists():
            brouillon = d.factures.filter(statut="brouillon").first()
            if not brouillon or brouillon.lignes.filter(deplacement__isnull=False).exists():
                continue
        try:
            faites.append(actions_metier.facturer_course(d, request.user))
        except ValidationError as e:
            attente.append(" ".join(e.messages))
    if faites:
        total = sum(f.total for f in faites)
        messages.success(request, f"{len(faites)} facture(s) préparée(s) automatiquement ({total:,.0f} Ar) : "
                                  "vérifiez-les puis validez-les.".replace(",", " "))
    for a in attente[:5]:
        messages.warning(request, a)
    if not faites and not attente:
        messages.info(request, "Aucune course terminée sans facture : tout est déjà facturé.")
    return redirect("liste", cle="factures")


def _valeurs_moto():
    """Valeurs proposées pour une nouvelle moto : type « Moto » (créé au besoin, permis A) et 2 places."""
    from parc.models import CategoriePermis, CategorieVehicule

    cat = CategorieVehicule.objects.filter(nom__iexact="moto").first()
    if not cat:
        cat = CategorieVehicule.objects.create(nom="Moto", permis_requis=CategoriePermis.objects.filter(code="A").first())
    from parc.models import TypeCarburant

    essence = TypeCarburant.objects.filter(nom__iexact="essence").first()
    return {"categorie": cat.pk, "nb_places": 2, **({"type_carburant": essence.pk} if essence else {})}


@login_required
def editer(request, cle, pk=None):
    module = _module(cle, request, "change" if pk else "add")
    if module.lecture_seule:
        raise PermissionDenied
    obj = get_object_or_404(module.model, pk=pk) if pk else None
    if obj is not None and cle == "demandes" and obj.demandeur_id != request.user.pk and not _voit_toutes_demandes(request.user):
        raise PermissionDenied
    Form = formulaire(module)
    initial = {}
    if not pk:
        for champ in ("demandeur", "evaluateur", "responsable", "responsable_suivi"):
            if champ in Form.base_fields:
                initial[champ] = request.user.pk
        # Pré-remplissage depuis un lien (ex. « Demander une recharge » depuis une carte : ?carte=12)
        for cle_get, val in request.GET.items():
            if cle_get in Form.base_fields and val:
                initial[cle_get] = val
        if module.cle == "ravitaillements":
            from parc.models import Vehicule

            initial.setdefault("date", timezone.localtime().strftime("%Y-%m-%dT%H:%M"))
            v = Vehicule.objects.filter(pk=initial.get("vehicule")).first() if str(initial.get("vehicule", "")).isdigit() else None
            if v:
                initial.setdefault("type_carburant", v.type_carburant_id)
                initial.setdefault("kilometrage", v.km_actuel)
                if v.chauffeur_principal_id:
                    initial.setdefault("chauffeur", v.chauffeur_principal_id)
        if module.cle == "motos":
            initial.update(_valeurs_moto())
        if module.cle == "caisse-mouvements":
            sens = request.GET.get("sens") if request.GET.get("sens") in ("entree", "sortie") else "entree"
            initial["sens"] = sens
            if request.GET.get("ouverture"):
                initial.update(categorie="Solde d'ouverture", libelle="Solde d'ouverture de la caisse")
            else:
                initial["categorie"] = "Apport" if sens == "entree" else "Achat divers"
            from finances.models import ModePaiement

            esp = ModePaiement.objects.filter(nom__iexact="Espèces").first()
            if esp:
                initial["mode"] = esp.pk
        if module.cle == "demandes" and request.method == "GET" and request.GET.get("whatsapp"):
            from .whatsapp import CLE_SESSION

            initial.update(request.session.pop(CLE_SESSION, {}))
    from . import engins

    engin = engins.engin_demande(request)
    form = Form(request.POST or None, request.FILES or None, instance=obj, initial=initial)
    engins.restreindre(form, engin)
    form = styliser(form)
    jeux = []
    for i, (t, FS) in enumerate(jeux_de_lignes(module)):
        kwargs = {}
        if module.cle == "evaluations" and not pk:
            from django.forms import inlineformset_factory
            from evaluations.models import CritereEvaluation, Evaluation, NoteCritere
            criteres = list(CritereEvaluation.objects.filter(actif=True))
            FS = inlineformset_factory(Evaluation, NoteCritere, fk_name="evaluation", fields=["critere", "note", "commentaire"],
                                       extra=len(criteres), can_delete=True)
            kwargs["initial"] = [{"critere": c.pk} for c in criteres]
        jeux.append((t, FS(request.POST or None, instance=obj or module.model(), prefix=f"l{i}", **kwargs)))
    for _, fs in jeux:
        for f in fs.forms:
            styliser(f)
        fs.modele_vide = styliser(fs.empty_form)
    if request.method == "POST":
        if form.is_valid() and all(fs.is_valid() for _, fs in jeux):
            try:
                with transaction.atomic():
                    nouvel = form.save(commit=False)
                    if not pk and hasattr(nouvel, "cree_par_id"):
                        nouvel.cree_par = request.user
                    if not pk and hasattr(nouvel, "demandeur_id") and not nouvel.demandeur_id:
                        nouvel.demandeur = request.user
                    if not pk and hasattr(nouvel, "evaluateur_id") and not nouvel.evaluateur_id:
                        nouvel.evaluateur = request.user
                    nouvel.save()
                    form.save_m2m()
                    for _, fs in jeux:
                        fs.instance = nouvel
                        fs.save()
                    if hasattr(nouvel, "recalculer") and getattr(nouvel, "statut", "") == "brouillon":
                        nouvel.recalculer()
                        nouvel.save()
                    if hasattr(nouvel, "calculer") and module.cle == "evaluations":
                        nouvel.calculer()
                        nouvel.save()
                messages.success(request, f"« {nouvel} » enregistré.")
                from .champs import creations

                for m in creations(form):
                    messages.info(request, m)
                for alerte in getattr(nouvel, "avertissements", lambda: [])():
                    messages.warning(request, alerte)
                if (module.cle == "demandes" and not pk and nouvel.statut == "brouillon"
                        and not request.user.has_perm("deplacements.approuver_demandedeplacement")):
                    messages.success(request, actions_metier.soumettre_demande(request, nouvel))
                if module.cle == "demandes" and request.user.has_perm("finances.add_facture"):
                    fe = actions_metier.facture_estimee(nouvel, request.user)
                    if fe:
                        messages.info(request, f"Facture déjà préparée en brouillon ({fe.total:,.0f} Ar estimés) : elle se mettra à jour "
                                               "toute seule avec les km réels au retour. Voir le cadre « Suivi de la course ».".replace(",", " "))
                    elif not nouvel.societe_id or not (nouvel.societe_facturee_id or nouvel.client_id):
                        messages.warning(request, "Pour que la facture se prépare toute seule, remplissez « Au nom de la société » "
                                                  "et « Société facturée » (ou « Client externe »).")
                if module.cle == "caisse-mouvements":
                    return redirect("caisse")
                facture = _facture_auto(request, nouvel)
                if facture:
                    return redirect("fiche", cle="factures", pk=facture.pk)
                return redirect("fiche", cle=cle, pk=nouvel.pk)
            except ValidationError as e:
                _messages_erreur(request, e)
        else:
            messages.error(request, _resume_erreurs(form, jeux))
    return render(request, "interface/formulaire.html", {
        "module": module, "form": form, "obj": obj, "jeux": jeux,
        "titre": f"Modifier « {obj} »" if obj else ("Nouvelle moto" if module.cle == "motos" else {"entree": "Entrée d'argent dans la caisse", "sortie": "Sortie d'argent de la caisse"}.get(request.GET.get("sens"), "Nouveau mouvement de caisse") if module.cle == "caisse-mouvements" else f"Nouveau — {module.model._meta.verbose_name}" + {"moto": " (moto)", "voiture": " (véhicule)"}.get(engin, "")),
    })


@login_required
@require_POST
def action(request, cle, pk, nom):
    module = _module(cle, request)
    if nom not in module.actions:
        raise Http404
    obj = get_object_or_404(module.model, pk=pk)
    try:
        messages.success(request, actions_metier.executer(nom, request, obj))
    except ValidationError as e:
        _messages_erreur(request, e)
    nouvelle = request.session.pop("fm_facture_creee", None)
    if nouvelle:
        return redirect("fiche", cle="factures", pk=nouvelle)
    return redirect("fiche", cle=cle, pk=pk)


@login_required
@require_POST
def supprimer(request, cle, pk):
    module = _module(cle, request, "delete")
    obj = get_object_or_404(module.model, pk=pk)
    try:
        nom = str(obj)
        obj.delete()
        messages.success(request, f"« {nom} » supprimé.")
        return redirect("liste", cle=cle)
    except (ProtectedError, ValidationError):
        messages.error(request, "Suppression impossible : cet élément est utilisé ailleurs ou protégé. Archivez-le plutôt.")
        return redirect("fiche", cle=cle, pk=pk)


STATUTS_FIGES = ("validee", "valide", "annulee", "annule", "payee", "partielle", "non_payee", "effectuee")


def est_modifiable(module, obj, user):
    return (not module.lecture_seule and user.has_perm(module.perm("change"))
            and getattr(obj, "statut", "brouillon") not in STATUTS_FIGES and not getattr(obj, "automatique", False))


def _resultats(user, q, limite=5):
    """Recherche dans tous les modules autorisés (et les comptes pour l'administrateur)."""
    groupes = []
    if len(q) < 2:
        return groupes
    for m in MODULES:
        if m.filtre_defaut or m.cle == "journal" or not m.recherche or not user.has_perm(m.perm("view")):
            continue
        cond = Q()
        for champ in m.recherche:
            cond |= Q(**{f"{champ}__icontains": q})
        qs = m.model.objects.filter(cond).distinct()
        total = qs.count()
        if not total:
            continue
        objets = [{"titre": str(o), "statut": o.get_statut_display() if hasattr(o, "get_statut_display") else "",
                   "url": f"/m/{m.cle}/{o.pk}/",
                   "url_modifier": f"/m/{m.cle}/{o.pk}/modifier/" if est_modifiable(m, o, user) else ""}
                  for o in qs[:limite]]
        groupes.append({"module": m.titre, "icone": m.icone, "cle": m.cle, "total": total, "objets": objets,
                        "url_tout": f"/m/{m.cle}/?q={q}"})
    if user.has_perm("auth.change_user"):
        us = User.objects.filter(Q(username__icontains=q) | Q(first_name__icontains=q) | Q(last_name__icontains=q))
        if us.exists():
            groupes.append({"module": "Utilisateurs", "icone": "users", "cle": "", "total": us.count(), "url_tout": "/utilisateurs/",
                            "objets": [{"titre": f"{u.username} — {u.get_full_name()}".rstrip(" —"), "statut": "",
                                        "url": f"/utilisateurs/{u.pk}/", "url_modifier": f"/utilisateurs/{u.pk}/"} for u in us[:limite]]})
    return groupes


@login_required
def recherche(request):
    q = request.GET.get("q", "").strip()
    return render(request, "interface/recherche.html", {"q": q, "resultats": _resultats(request.user, q, 10),
                                                        "titre": "Recherche"})


@login_required
def recherche_api(request):
    from django.http import JsonResponse

    q = request.GET.get("q", "").strip()
    return JsonResponse({"q": q, "groupes": _resultats(request.user, q, 4)})


@login_required
def assistant(request):
    choix = request.GET.get("q")
    reponse = None
    for code, question, icone, fn in QUESTIONS:
        if code == choix:
            titre, lignes, source, lien = fn()
            reponse = {"question": question, "titre": titre, "lignes": lignes, "source": source, "lien": lien}
    return render(request, "interface/assistant.html", {"questions": QUESTIONS, "reponse": reponse, "choix": choix,
                                                        "titre": "Assistant intelligent"})


@login_required
def notifications(request):
    if request.method == "POST":
        request.user.notifications.filter(lue=False).update(lue=True)
        messages.success(request, "Toutes les notifications sont marquées comme lues.")
        return redirect("notifications")
    notes = request.user.notifications.all()[:100]
    photos_o = None
    if request.user.has_perm("maintenance.change_entretien"):
        from core.photos import occupation

        photos_o = occupation()
    return render(request, "interface/notifications.html", {"notes": notes, "titre": "Notifications", "photos_o": photos_o})


@login_required
def ouvrir_notification(request, pk):
    n = get_object_or_404(Notification, pk=pk, destinataire=request.user)
    n.marquer_lue()
    return redirect(n.lien or "notifications")


# --- Utilisateurs et rôles ----------------------------------------------------
class UtilisateurForm(forms.Form):
    username = forms.CharField(label="Nom d'utilisateur", max_length=150, help_text="Un seul mot, sans espace.")
    first_name = forms.CharField(label="Prénom", max_length=150, required=False)
    last_name = forms.CharField(label="Nom", max_length=150, required=False)
    roles = forms.ModelMultipleChoiceField(label="Rôles", queryset=Group.objects.order_by("name"),
                                           widget=forms.CheckboxSelectMultiple, required=False)
    is_active = forms.BooleanField(label="Compte actif", required=False, initial=True)
    password = forms.CharField(label="Mot de passe provisoire", required=False, widget=forms.PasswordInput,
                               help_text="L'utilisateur le changera et choisira sa question secrète à sa première connexion.")

    def __init__(self, *args, utilisateur=None, **kwargs):
        self.utilisateur = utilisateur
        super().__init__(*args, **kwargs)
        if utilisateur is None:
            self.fields["password"].required = True

    def clean_username(self):
        u = self.cleaned_data["username"].strip()
        if " " in u:
            raise forms.ValidationError("Pas d'espace dans le nom d'utilisateur.")
        if User.objects.filter(username__iexact=u).exclude(pk=getattr(self.utilisateur, "pk", None)).exists():
            raise forms.ValidationError("Ce nom d'utilisateur existe déjà.")
        return u

    def clean_password(self):
        p = self.cleaned_data.get("password")
        if p:
            validate_password(p, self.utilisateur)
        return p


def _admin_utilisateurs(request):
    if not request.user.has_perm("auth.change_user"):
        raise PermissionDenied


@login_required
def utilisateurs(request):
    _admin_utilisateurs(request)
    users = User.objects.prefetch_related("groups").order_by("-is_active", "username")
    return render(request, "interface/utilisateurs.html", {"users": users, "titre": "Utilisateurs et rôles"})


@login_required
def utilisateur_editer(request, pk=None):
    _admin_utilisateurs(request)
    u = get_object_or_404(User, pk=pk) if pk else None
    initial = {"username": u.username, "first_name": u.first_name, "last_name": u.last_name,
               "roles": u.groups.all(), "is_active": u.is_active} if u else None
    form = UtilisateurForm(request.POST or None, initial=initial, utilisateur=u)
    styliser(form)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        if u and u == request.user and not d["is_active"]:
            messages.error(request, "Vous ne pouvez pas désactiver votre propre compte.")
        else:
            with transaction.atomic():
                cible = u or User(username=d["username"])
                cible.username, cible.first_name, cible.last_name = d["username"], d["first_name"], d["last_name"]
                cible.is_active = d["is_active"]
                cible.is_staff = bool(d["roles"]) or cible.is_superuser
                if d["password"]:
                    cible.set_password(d["password"])
                cible.save()
                cible.groups.set(d["roles"])
                JournalActivite.ecrire("permission" if u else "creation", cible, request.user, module="utilisateurs",
                                       reference=cible.username, nouvelle={"roles": [g.name for g in d["roles"]], "actif": cible.is_active})
            messages.success(request, f"Compte « {cible.username} » enregistré.")
            return redirect("utilisateurs")
    return render(request, "interface/utilisateur_form.html", {"form": form, "u": u,
                                                               "titre": f"Modifier {u.username}" if u else "Nouvel utilisateur"})


# --- Paramètres ---------------------------------------------------------------
class EntrepriseForm(forms.ModelForm):
    class Meta:
        model = Entreprise
        fields = ["nom", "sigle", "logo", "adresse", "telephone", "email", "nif", "stat", "rcs"]


@login_required
def parametres(request):
    if not request.user.has_perm("core.change_entreprise"):
        raise PermissionDenied
    ent = Entreprise.actuelle()
    form = styliser(EntrepriseForm(request.POST or None, request.FILES or None, instance=ent))
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Coordonnées de l'entreprise enregistrées.")
        return redirect("parametres")
    refs = [m for m in MODULES if m.reference and request.user.has_perm(m.perm("view"))]
    return render(request, "interface/parametres.html", {"form": form, "refs": refs, "titre": "Paramètres"})


@login_required
def facture_imprimer(request, pk):
    from finances.models import Facture
    from .lettres import en_lettres

    if not request.user.has_perm("finances.view_facture"):
        raise PermissionDenied
    f = get_object_or_404(Facture.objects.select_related("societe_emettrice", "societe_cliente", "client"), pk=pk)
    return render(request, "interface/facture_imprimer.html", {
        "f": f, "em": f.societe_emettrice, "dest": f.destinataire, "lignes": f.lignes.all(),
        "lettres": en_lettres(abs(f.total)).capitalize(), "titre": str(f)})


def logo_societe(request, pk):
    """Logo d'une société (public : il figure sur les factures). Les autres documents restent privés."""
    from django.http import FileResponse
    from core.models import Societe

    s = get_object_or_404(Societe, pk=pk)
    if not s.logo:
        raise Http404
    rep = FileResponse(s.logo.open("rb"))
    rep["Cache-Control"] = "public, max-age=3600"
    return rep
