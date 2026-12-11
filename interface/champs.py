"""Champs « suggestion + saisie libre ».

- Listes de référence (type de véhicule, carburant, service…) : on choisit une suggestion ou on écrit une nouvelle valeur ;
  si elle n'existe pas, elle est créée automatiquement (ex. « Mini bus »).
- Textes libres (marque, station, garage, assureur, lieux…) : suggestions tirées de ce qui a déjà été saisi.
"""
from django import forms
from django.db import models

# Listes de référence créables à la volée : modèle → message d'information après création
CREABLES = {
    "parc.CategorieVehicule": "Nouveau type de véhicule « {} » créé : indiquez son tarif au km dans Paramètres → Types de véhicule et tarifs.",
    "parc.TypeCarburant": "Nouveau type de carburant « {} » créé.",
    "maintenance.TypeEntretien": "Nouveau type d'entretien « {} » créé.",
    "core.Departement": "Nouveau service « {} » créé.",
    "finances.CategorieDepense": "Nouvelle catégorie de dépense « {} » créée.",
    "finances.ModePaiement": "Nouveau mode de paiement « {} » créé.",
    "finances.Client": "Nouveau client externe « {} » créé : complétez son adresse et son NIF dans Finances → Clients.",
}

# Textes libres avec suggestions (tirées de ce qui a déjà été saisi ; + noms des prestataires pour certains)
TEXTES_SUGGERES = ("fournisseur", "compagnie", "garage", "station", "couverture", "lieu_depart", "destination", "porteur",
                   "marque", "modele", "couleur", "carrosserie", "contact_assureur", "organisme", "centre", "fonction", "categorie",
                   "beneficiaire")
AVEC_PRESTATAIRES = ("fournisseur", "compagnie", "garage", "station")


def _norm(t):
    return " ".join(str(t or "").split()).casefold()


class SaisieAvecSuggestions(forms.TextInput):
    """Zone de texte + liste de suggestions (<datalist>) : on peut choisir ou écrire autre chose."""

    def __init__(self, suggestions=(), attrs=None):
        super().__init__(attrs)
        self.suggestions = suggestions

    def get_context(self, name, value, attrs):
        ctx = super().get_context(name, value, attrs)
        ctx["widget"]["attrs"]["list"] = f"liste-{attrs.get('id', name)}"
        ctx["widget"]["attrs"]["autocomplete"] = "off"
        return ctx

    def render(self, name, value, attrs=None, renderer=None):
        attrs = attrs or {}
        html = super().render(name, value, attrs, renderer)
        from django.utils.html import escape

        from django.utils.safestring import mark_safe

        options = "".join(f'<option value="{escape(s)}"></option>' for s in self.suggestions)
        return mark_safe(f'{html}<datalist id="liste-{escape(attrs.get("id", name))}">{options}</datalist>')


class ReferenceLibre(forms.ModelChoiceField):
    """Choix dans une liste de référence, ou nouvelle valeur créée automatiquement."""

    def __init__(self, queryset, *args, **kwargs):
        kwargs.pop("empty_label", None)
        kwargs.pop("limit_choices_to", None)
        kwargs.pop("to_field_name", None)
        kwargs.pop("blank", None)
        super().__init__(queryset, *args, **kwargs)
        self.cree = None
        self.widget = SaisieAvecSuggestions()
        self._rafraichir()

    def _rafraichir(self):
        self.widget.suggestions = [str(o) for o in self.queryset.all()[:200]]

    def prepare_value(self, value):
        if isinstance(value, models.Model):
            return str(value)
        if value not in (None, ""):
            try:
                return str(self.queryset.get(pk=value))
            except (self.queryset.model.DoesNotExist, ValueError, TypeError):
                return value
        return ""

    def to_python(self, value):
        texte = " ".join(str(value or "").split())
        if not texte:
            return None
        if texte.isdigit():
            o = self.queryset.filter(pk=int(texte)).first()
            if o:
                return o
        for o in self.queryset.all():
            if _norm(o) == _norm(texte) or _norm(getattr(o, "nom", "")) == _norm(texte):
                return o
        Model = self.queryset.model
        o = Model.objects.filter(nom__iexact=texte).first()
        if o:
            return o
        o = Model.objects.create(nom=texte[:Model._meta.get_field("nom").max_length])
        self.cree = o
        return o

    def validate(self, value):
        forms.Field.validate(self, value)


def _sans_accents(t):
    import unicodedata

    return unicodedata.normalize("NFKD", _norm(t)).encode("ascii", "ignore").decode()


class ReferenceStricte(forms.ModelChoiceField):
    """Saisie libre avec suggestions, mais l'élément doit exister (véhicule, chauffeur, société, utilisateur…)."""

    def __init__(self, queryset, libelle=str, module_url=None, *args, **kwargs):
        for k in ("empty_label", "limit_choices_to", "to_field_name", "blank"):
            kwargs.pop(k, None)
        super().__init__(queryset, *args, **kwargs)
        self.libelle = libelle
        self.module_url = module_url
        self.widget = SaisieAvecSuggestions([libelle(o) for o in queryset.all()[:500]])

    def prepare_value(self, value):
        if isinstance(value, models.Model):
            return self.libelle(value)
        if value not in (None, ""):
            try:
                return self.libelle(self.queryset.get(pk=value))
            except (self.queryset.model.DoesNotExist, ValueError, TypeError):
                return value
        return ""

    def to_python(self, value):
        texte = " ".join(str(value or "").split())
        if not texte:
            return None
        if texte.isdigit():
            o = self.queryset.filter(pk=int(texte)).first()
            if o:
                return o
        t = _sans_accents(texte)
        objets = list(self.queryset.all()[:5000])
        for o in objets:  # libellé exact (avec ou sans l'état, ex. « — Hors service (HS) »)
            if t in (_sans_accents(self.libelle(o)), _sans_accents(str(o))):
                return o
        Model = self.queryset.model
        for cle in ("immatriculation", "matricule", "sigle", "username", "numero", "nom"):
            try:
                Model._meta.get_field(cle)
            except Exception:
                continue
            o = self.queryset.filter(**{f"{cle}__iexact": texte}).first()
            if o:
                return o
        debut = [o for o in objets if _sans_accents(str(o)).startswith(t) or _sans_accents(self.libelle(o)).startswith(t)]
        if len(debut) == 1:  # « 5548 TBF » pour « 5548 TBF — Mitsubishi L200 »
            return debut[0]
        if len(debut) > 1:
            raise forms.ValidationError(f"Plusieurs résultats pour « {texte} » : choisissez la bonne suggestion dans la liste.")
        nom = Model._meta.verbose_name
        raise forms.ValidationError(f"« {texte} » n'existe pas dans les {Model._meta.verbose_name_plural} : choisissez une "
                                    f"suggestion, ou créez d'abord ce {nom} dans son menu.")

    def validate(self, value):
        forms.Field.validate(self, value)


# Autres façons d'écrire une valeur de liste (clé de la valeur → mots acceptés, sans accents)
SYNONYMES_CHOIX = {
    "correctif": ["curatif", "entretien curatif", "correctif", "entretien correctif", "reparation", "reparation corrective",
                  "panne", "depannage"],
    "preventif": ["preventif", "entretien preventif", "entretien", "revision", "periodique"],
    "haute": ["urgent", "urgente", "urgence", "tres urgent", "elevee", "eleve", "haut"],
    "critique": ["tres urgent critique", "grave", "immediat", "bloquant"],
    "faible": ["pas urgent", "basse", "bas", "peu urgent"],
    "normale": ["normal", "moyen", "moyenne"],
}


class ChoixTexte(forms.TypedChoiceField):
    """Liste fixe (statut, type de course…) présentée comme une saisie avec suggestions."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.widget = SaisieAvecSuggestions([str(l) for k, l in self.choices if k not in (None, "")])

    def prepare_value(self, value):
        for k, l in self.choices:
            if str(k) == str(value) and k not in (None, ""):
                return str(l)
        return value or ""

    def to_python(self, value):
        texte = " ".join(str(value or "").split())
        if not texte:
            return ""
        t = _sans_accents(texte)
        for k, l in self.choices:
            nl = _sans_accents(l)
            dedans = nl[nl.find("(") + 1:nl.find(")")] if "(" in nl and ")" in nl else None
            if k not in (None, "") and t in (_sans_accents(k), nl, dedans):
                return k
        for k, l in self.choices:
            if k not in (None, "") and t in SYNONYMES_CHOIX.get(str(k), []):
                return k
        debut = [k for k, l in self.choices if k not in (None, "") and _sans_accents(l).startswith(t)]
        if len(debut) == 1:
            return debut[0]
        possibles = " / ".join(str(l) for k, l in self.choices if k not in (None, ""))
        raise forms.ValidationError(f"« {texte} » n'est pas possible ici. Choisissez parmi : {possibles}.")

    def valid_value(self, value):
        return any(str(k) == str(value) for k, l in self.choices)


def appliquer(form):
    """Remplace les listes de référence par des saisies libres et ajoute les suggestions aux textes."""
    model = form._meta.model
    label = model._meta.label
    for nom, champ in list(form.fields.items()):
        try:
            f = model._meta.get_field(nom)
        except Exception:
            continue
        if isinstance(champ, forms.ModelChoiceField) and not isinstance(champ, forms.ModelMultipleChoiceField) \
                and f.is_relation and f.related_model._meta.label in CREABLES:
            nouveau = ReferenceLibre(f.related_model.objects.all(), required=champ.required, label=champ.label,
                                     help_text=champ.help_text or "Choisissez une suggestion ou écrivez une nouvelle valeur.",
                                     initial=champ.initial)
            nouveau.widget.attrs.update(champ.widget.attrs)
            nouveau.widget.attrs.setdefault("placeholder", "Choisir ou écrire…")
            form.fields[nom] = nouveau
        elif isinstance(champ, forms.ModelChoiceField) and not isinstance(champ, forms.ModelMultipleChoiceField) and f.is_relation:
            libelle = getattr(champ, "label_from_instance", str)
            nouveau = ReferenceStricte(champ.queryset, libelle, required=champ.required, label=champ.label,
                                       help_text=champ.help_text or "Tapez quelques lettres puis choisissez dans les suggestions.",
                                       initial=champ.initial)
            nouveau.widget.attrs.update(champ.widget.attrs)
            nouveau.widget.attrs.setdefault("placeholder", "Tapez pour chercher…")
            form.fields[nom] = nouveau
        elif isinstance(champ, forms.TypedChoiceField) and getattr(f, "choices", None) and not isinstance(champ, ChoixTexte):
            nouveau = ChoixTexte(choices=champ.choices, coerce=champ.coerce, empty_value=champ.empty_value,
                                 required=champ.required, label=champ.label, help_text=champ.help_text, initial=champ.initial)
            nouveau.widget.attrs.update(champ.widget.attrs)
            nouveau.widget.attrs.setdefault("placeholder", "Choisir…")
            form.fields[nom] = nouveau
        elif nom in TEXTES_SUGGERES and isinstance(champ, forms.CharField) and not isinstance(champ.widget, forms.Textarea):
            valeurs = [v for v in model.objects.exclude(**{f"{nom}__in": ["", None]}).values_list(nom, flat=True)
                       .distinct().order_by(nom)[:150] if v]
            if model._meta.label == "finances.MouvementCaisse" and nom == "categorie":
                valeurs = list(dict.fromkeys(list(model.CATEGORIES) + valeurs))
            if nom in AVEC_PRESTATAIRES:
                from core.models import Prestataire

                valeurs = list(dict.fromkeys(list(Prestataire.objects.filter(actif=True).values_list("nom", flat=True)) + valeurs))
            w = SaisieAvecSuggestions(valeurs, attrs=champ.widget.attrs)
            champ.widget = w
    return form


def creations(form):
    """Messages pour les valeurs nouvellement créées pendant la validation du formulaire."""
    msgs = []
    for champ in form.fields.values():
        if isinstance(champ, ReferenceLibre) and champ.cree:
            msgs.append(CREABLES[champ.cree._meta.label].format(champ.cree))
    return msgs
