"""« Nouveau plein » : choisir le véhicule, puis le formulaire s'ouvre déjà rempli."""
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render

from parc.models import Vehicule


@login_required
def nouveau_plein(request):
    if not request.user.has_perm("carburant.add_ravitaillement"):
        raise PermissionDenied
    pk = request.GET.get("vehicule")
    if pk and pk.isdigit() and Vehicule.objects.filter(pk=pk).exists():
        return redirect(f"/m/ravitaillements/nouveau/?vehicule={pk}")
    vehicules = Vehicule.objects.exclude(statut="archive").select_related("categorie", "chauffeur_principal").order_by("immatriculation")
    return render(request, "interface/plein.html", {"vehicules": vehicules})
