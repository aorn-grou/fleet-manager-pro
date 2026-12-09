"""Mise en forme des valeurs et des formulaires pour l'interface."""
import datetime
from decimal import Decimal

from django import forms
from django.db import models
from django.forms import inlineformset_factory, modelform_factory
from django.utils import timezone
from django.utils.html import format_html

MOTS_ARGENT = ("montant", "solde", "cout", "total", "tarif", "prix", "frais", "remise", "reste")
COULEURS = {
    # vert
    "disponible": "vert", "active": "vert", "valide": "vert", "validee": "vert", "payee": "vert", "termine": "vert",
    "terminee": "vert", "effectuee": "vert", "resolu": "vert", "cloture": "gris", "favorable": "vert", "fait": "vert",
    # bleu / indigo
    "reserve": "indigo", "reservee": "indigo", "approuvee": "bleu", "en_deplacement": "cyan", "en_cours": "cyan",
    "affecte": "indigo", "programme": "bleu", "retour": "cyan", "facturee": "indigo", "non_payee": "orange",
    # orange
    "en_attente": "orange", "brouillon": "gris", "propose": "gris", "partielle": "orange", "en_reparation": "orange",
    "conge": "orange", "absent": "orange", "signale": "orange", "analyse": "orange", "traitement": "bleu",
    "contre_visite": "orange", "bloquee": "orange", "moyen": "orange", "haute": "orange",
    # rouge
    "immobilise": "rouge", "refusee": "rouge", "annulee": "rouge", "annule": "rouge", "suspendu": "rouge",
    "expiree": "rouge", "defavorable": "rouge", "grave": "rouge", "critique": "rouge",
    "archive": "gris", "archivee": "gris", "mineur": "gris", "faible": "gris", "normale": "bleu",
}


def ar(v):
    if v is None or v == "":
        return "—"
    return f"{Decimal(v):,.0f} Ar".replace(",", " ")


def libelle_champ(model, nom):
    try:
        return model._meta.get_field(nom).verbose_name.capitalize()
    except Exception:
        return nom.replace("_", " ").capitalize()


def valeur(obj, nom):
    """Valeur affichable (HTML sûr) d'un champ."""
    try:
        f = obj._meta.get_field(nom)
    except Exception:
        f = None
    v = getattr(obj, nom, None)
    if callable(v):
        v = v()
    if f is not None and f.choices:
        affiche = getattr(obj, f"get_{nom}_display")()
        if v in (None, ""):
            return format_html('<span class="vide">—</span>')
        if nom in ("statut", "gravite", "resultat", "urgence", "etat_general"):
            return format_html('<span class="badge badge-{}">{}</span>', COULEURS.get(v, "gris"), affiche)
        return affiche
    if v is None or v == "":
        return format_html('<span class="vide">—</span>')
    if isinstance(v, bool):
        return format_html('<span class="badge badge-{}">{}</span>', "vert" if v else "gris", "Oui" if v else "Non")
    if isinstance(v, Decimal) and any(m in nom for m in MOTS_ARGENT) and "taux" not in nom:
        return ar(v)
    if isinstance(v, datetime.datetime):
        return timezone.localtime(v).strftime("%d/%m/%Y %H:%M")
    if isinstance(v, datetime.date):
        return v.strftime("%d/%m/%Y")
    if nom in ("consommation", "conso_moyenne", "conso_theorique"):
        return f"{v} L/100 km".replace(".", ",")
    if nom == "km_parcourus":
        return f"{v:,} km".replace(",", " ")
    if isinstance(v, int) and nom.startswith("km") or nom in ("kilometrage", "distance_reelle"):
        return f"{v:,} km".replace(",", " ")
    if nom == "logo" and v and obj._meta.model_name == "societe":
        return format_html('<img src="/societes/{}/logo/" alt="" style="height:38px;max-width:140px;object-fit:contain">', obj.pk)
    if isinstance(v, (models.fields.files.FieldFile,)):
        return format_html('<span class="vide">fichier joint</span>') if v else "—"
    if isinstance(v, list):
        return format_html("<br>".join(["{}"] * len(v)), *v) if v else format_html('<span class="vide">—</span>')
    return str(v)


def _libelle_vehicule(v):
    etat = "" if v.statut in ("disponible", "reserve") else f" — {v.get_statut_display()}"
    return f"{v}{etat}"


# --------------------------------------------------------------------------- saisie libre avec suggestions
def styliser(form):
    from parc.models import Vehicule

    from .champs import appliquer

    for champ in form.fields.values():
        if isinstance(champ, forms.ModelChoiceField) and getattr(champ.queryset, "model", None) is Vehicule:
            champ.label_from_instance = _libelle_vehicule  # « 8857 TBR — Fiat Ducato — Hors service (HS) »
    if hasattr(form, "_meta"):
        appliquer(form)

    for nom, champ in form.fields.items():
        w = champ.widget
        if isinstance(w, forms.CheckboxInput):
            w.attrs["class"] = "case"
            continue
        if isinstance(w, forms.CheckboxSelectMultiple):
            champ.large = True
            continue
        if isinstance(w, forms.DateTimeInput):
            champ.widget = forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M")
            w = champ.widget
        elif isinstance(w, forms.DateInput):
            champ.widget = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
            w = champ.widget
        elif isinstance(w, forms.Textarea):
            w.attrs["rows"] = 3
            champ.large = True
        elif isinstance(w, forms.ClearableFileInput):
            w.attrs["class"] = "fichier"
            continue
        w.attrs["class"] = (w.attrs.get("class", "") + " inp").strip()
        if isinstance(w, forms.Select) and not isinstance(w, forms.SelectMultiple):
            w.attrs["class"] += " sel"
    return form


def formulaire(module):
    model = module.model
    exclure = list(module.exclure) + ["cree_par"]
    m2m = [f.name for f in model._meta.many_to_many]
    Form = modelform_factory(model, exclude=exclure,
                             widgets={n: forms.CheckboxSelectMultiple for n in m2m})
    return Form


def jeux_de_lignes(module):
    from django.apps import apps

    res = []
    for modele, fk, champs in module.lignes:
        Ligne = apps.get_model(modele)
        FS = inlineformset_factory(module.model, Ligne, fk_name=fk, fields=champs, extra=3, can_delete=True)
        res.append((Ligne._meta.verbose_name_plural.capitalize(), FS))
    return res
