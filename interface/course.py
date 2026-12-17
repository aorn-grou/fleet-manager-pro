"""
Suivi d'une course depuis la fiche de la demande, en 3 gestes :
  Départ (km de départ)  →  Retour (km de retour)  →  Facture (déjà préparée, mise à jour au retour).
"""
from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from deplacements.models import DemandeDeplacement, Deplacement

from . import actions as actions_metier

ETAPES = [("demande", "Demande", "clipboard-list"), ("approbation", "Approbation", "check"),
          ("depart", "Départ", "navigation"), ("retour", "Retour (km)", "flag"), ("facture", "Facture", "receipt")]


def etat_course(d):
    """Pour la fiche de la demande : étape actuelle, bouton à proposer, facture liée."""
    dep = getattr(d, "deplacement", None)
    facture = d.factures.exclude(statut="annulee").order_by("-pk").first()
    if d.statut in ("annulee", "refusee"):
        faite = 1
    elif facture and facture.statut != "brouillon":
        faite = 5
    elif dep and dep.statut in ("retour", "valide"):
        faite = 4
    elif dep:
        faite = 3
    elif d.statut in ("approuvee", "reservee"):
        faite = 2
    else:
        faite = 1
    bouton = None
    if d.statut in ("approuvee", "reservee") and not dep:
        bouton = ("Enregistrer le départ", f"/demandes/{d.pk}/depart/", "navigation")
    elif dep and dep.statut == "en_cours":
        bouton = ("Enregistrer le retour (km)", f"/demandes/{d.pk}/retour/", "flag")
    return {"etapes": [(lib, ic, i < faite, i == faite) for i, (_, lib, ic) in enumerate(ETAPES)],
            "bouton": bouton, "facture": facture, "deplacement": dep, "annulee": d.statut in ("annulee", "refusee"),
            "manque_societe": not d.societe_id or not (d.societe_facturee_id or d.client_id)}


class FormDepart(forms.Form):
    depart_reel = forms.DateTimeField(label="Date et heure de départ", widget=forms.DateTimeInput(attrs={"type": "datetime-local"}))
    km_depart = forms.IntegerField(label="Odomètre au départ (km lus sur le compteur ou le GPS)", min_value=0)
    carburant_depart = forms.CharField(label="Niveau de carburant au départ", required=False,
                                       widget=forms.TextInput(attrs={"placeholder": "Ex. : plein, 3/4, moitié"}))
    etat_depart = forms.CharField(label="État du véhicule au départ (facultatif)", required=False, widget=forms.Textarea(attrs={"rows": 2}))
    confirmer_km = forms.BooleanField(label="Je confirme ce kilométrage malgré l'alerte", required=False)

    def __init__(self, *args, vehicule=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.vehicule = vehicule

    def clean(self):
        cd = super().clean()
        km, v = cd.get("km_depart"), self.vehicule
        if km is not None and v is not None and v.km_actuel and km < v.km_actuel and not cd.get("confirmer_km"):
            self.add_error("km_depart", f"Le dernier kilométrage connu de {v.immatriculation} est {v.km_actuel} km : "
                                        f"{km} km est plus petit. Vérifiez l'odomètre (compteur ou GPS), "
                                        "ou cochez la case de confirmation.")
        return cd


class FormRetour(forms.Form):
    retour_reel = forms.DateTimeField(label="Date et heure de retour", widget=forms.DateTimeInput(attrs={"type": "datetime-local"}))
    km_retour = forms.IntegerField(label="Odomètre au retour (km lus sur le compteur ou le GPS)", min_value=0)
    frais_supplementaires = forms.DecimalField(label="Frais supplémentaires (Ar) : péage, parking…", required=False, min_value=0)
    carburant_retour = forms.CharField(label="Niveau de carburant au retour", required=False)
    incidents = forms.CharField(label="Incidents ou remarques (facultatif)", required=False, widget=forms.Textarea(attrs={"rows": 2}))
    confirmer_km = forms.BooleanField(label="Je confirme ce kilométrage malgré l'alerte", required=False)

    def __init__(self, *args, deplacement=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.deplacement = deplacement

    def clean(self):
        cd = super().clean()
        km, dep = cd.get("km_retour"), self.deplacement
        if km is None or dep is None or cd.get("confirmer_km"):
            return cd
        if km < dep.km_depart:
            return cd  # le modèle refuse déjà ce cas
        distance = km - dep.km_depart
        prevue = dep.demande.distance_estimee if dep.demande_id else None
        if prevue and distance > 20 and distance > 2 * float(prevue):
            self.add_error("km_retour", f"{distance} km parcourus alors que le trajet prévu fait environ {prevue:.0f} km "
                                        "(plus du double). Vérifiez l'odomètre (compteur ou GPS), "
                                        "ou cochez la case de confirmation si le détour est réel.")
        elif distance > 1500:
            self.add_error("km_retour", f"{distance} km en une seule course, cela paraît beaucoup. Vérifiez l'odomètre, "
                                        "ou cochez la case de confirmation.")
        return cd


def _maintenant():
    return timezone.localtime().replace(second=0, microsecond=0).strftime("%Y-%m-%dT%H:%M")


def _styliser(form):
    for f in form.fields.values():
        f.widget.attrs.setdefault("class", "inp")
    return form


@login_required
def depart(request, pk):
    d = get_object_or_404(DemandeDeplacement, pk=pk)
    if not request.user.has_perm("deplacements.add_deplacement"):
        raise PermissionDenied
    if hasattr(d, "deplacement"):
        messages.info(request, "Le départ de cette course est déjà enregistré.")
        return redirect("fiche", cle="demandes", pk=d.pk)
    v, c = d.vehicule_demande, d.chauffeur
    manque = [x for x, ok in [("le véhicule", v), ("le chauffeur", c)] if not ok]
    if manque:
        messages.error(request, f"Choisissez d'abord {' et '.join(manque)} dans la demande (bouton « Modifier »), puis revenez ici.")
        return redirect("fiche", cle="demandes", pk=d.pk)
    form = _styliser(FormDepart(request.POST or None, vehicule=v, initial={"depart_reel": _maintenant(), "km_depart": v.km_actuel}))
    if request.method == "POST" and form.is_valid():
        donnees = {k: val for k, val in form.cleaned_data.items() if k != "confirmer_km"}
        dep = Deplacement(demande=d, vehicule=v, chauffeur=c, **donnees)
        try:
            dep.full_clean()
            dep.save()
            messages.success(request, f"Départ enregistré : {v.immatriculation} est en route. Au retour, cliquez sur « Enregistrer le retour (km) ».")
            return redirect("fiche", cle="demandes", pk=d.pk)
        except ValidationError as e:
            for champ, erreurs in getattr(e, "message_dict", {"__all__": e.messages}).items():
                for err in erreurs:
                    form.add_error(champ if champ in form.fields else None, err)
            messages.error(request, " ".join(e.messages))
    return render(request, "interface/course_etape.html", {
        "titre": f"Départ de la course {d.numero}", "d": d, "form": form, "icone": "navigation",
        "aide": f"{d.trajet} · véhicule {v.immatriculation} · chauffeur {c}. Le kilométrage proposé est le dernier connu du véhicule : "
                "vérifiez-le sur le compteur."})


@login_required
def retour(request, pk):
    d = get_object_or_404(DemandeDeplacement, pk=pk)
    dep = getattr(d, "deplacement", None)
    if not request.user.has_perm("deplacements.change_deplacement"):
        raise PermissionDenied
    if dep is None:
        messages.error(request, "Enregistrez d'abord le départ de la course.")
        return redirect("fiche", cle="demandes", pk=d.pk)
    if dep.statut != "en_cours":
        messages.info(request, "Le retour de cette course est déjà enregistré.")
        return redirect("fiche", cle="demandes", pk=d.pk)
    form = _styliser(FormRetour(request.POST or None, deplacement=dep, initial={"retour_reel": _maintenant()}))
    if request.method == "POST" and form.is_valid():
        cd = form.cleaned_data
        dep.retour_reel, dep.km_retour = cd["retour_reel"], cd["km_retour"]
        dep.frais_supplementaires = cd["frais_supplementaires"] or 0
        dep.carburant_retour, dep.incidents = cd["carburant_retour"], cd["incidents"]
        try:
            dep.full_clean()
            dep.save()
        except ValidationError as e:
            for champ, erreurs in getattr(e, "message_dict", {"__all__": e.messages}).items():
                for err in erreurs:
                    form.add_error(champ if champ in form.fields else None, err)
            messages.error(request, " ".join(e.messages))
        else:
            messages.success(request, f"Retour enregistré : {dep.distance_reelle} km parcourus, coût {dep.cout:,.0f} Ar.".replace(",", " "))
            from .views import _facture_auto

            f = _facture_auto(request, dep)
            return redirect("fiche", cle="factures", pk=f.pk) if f else redirect("fiche", cle="demandes", pk=d.pk)
    return render(request, "interface/course_etape.html", {
        "titre": f"Retour de la course {d.numero}", "d": d, "form": form, "icone": "flag",
        "aide": f"{d.trajet} · {dep.vehicule.immatriculation} · parti le {timezone.localtime(dep.depart_reel):%d/%m/%Y à %H:%M} "
                f"avec {dep.km_depart} km au compteur. Distance = km retour − km départ ; la facture se met à jour toute seule."})
