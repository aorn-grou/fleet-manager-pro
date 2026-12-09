"""Choix « Véhicules / Motos » dans les pages liées à un véhicule (entretiens, visites, assurances, pleins…)."""
from django.db.models import Q

ENGINS = {"voiture": ("Véhicules", "car"), "moto": ("Motos", "bike")}
SANS_CHOIX = {"vehicules", "motos"}


def condition_moto(prefixe=""):
    return Q(**{f"{prefixe}categorie__nom__icontains": "moto"})


def champ_vehicule(model):
    """Nom du champ qui pointe vers un véhicule (vehicule, vehicule_demande…), sinon None."""
    from parc.models import Vehicule

    for f in model._meta.get_fields():
        if f.concrete and f.is_relation and f.many_to_one and f.related_model is Vehicule:
            return f.name
    return None


def a_le_choix(module):
    if module.cle in SANS_CHOIX:
        return False
    return bool(champ_vehicule(module.model)) or module.model._meta.label == "core.Document"


def engin_demande(request):
    e = request.GET.get("engin", "")
    return e if e in ENGINS else ""


def filtrer(qs, module, engin):
    if not engin or not a_le_choix(module):
        return qs
    nom = champ_vehicule(module.model)
    if nom:
        cond = condition_moto(f"{nom}__")
        return qs.filter(cond) if engin == "moto" else qs.filter(**{f"{nom}__isnull": False}).exclude(cond)
    # Documents : rattachés à un objet quelconque ; on garde ceux des véhicules du bon type
    from django.contrib.contenttypes.models import ContentType

    from parc.models import Vehicule

    motos = Vehicule.objects.filter(condition_moto())
    ids = (motos if engin == "moto" else Vehicule.objects.exclude(pk__in=motos)).values_list("pk", flat=True)
    return qs.filter(type_objet=ContentType.objects.get_for_model(Vehicule), id_objet__in=list(ids))


def restreindre(form, engin):
    """Dans un formulaire, ne propose que des motos (ou que des voitures) dans la case véhicule."""
    if not engin:
        return
    nom = champ_vehicule(form._meta.model)
    if nom and nom in form.fields and hasattr(form.fields[nom], "queryset"):
        qs = form.fields[nom].queryset
        form.fields[nom].queryset = qs.filter(condition_moto()) if engin == "moto" else qs.exclude(condition_moto())
        form.fields[nom].label = "Moto" if engin == "moto" else form.fields[nom].label
