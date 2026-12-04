"""Première installation : création du compte administrateur en ligne (une seule fois)."""
from django.contrib import admin
from django.contrib.auth import get_user_model, login
from django.contrib.auth.models import Group
from django.db import transaction
from django.shortcuts import redirect, render

from .forms import PremierAdministrateurForm
from .models import JournalActivite


def administrateur_existe():
    return get_user_model().objects.filter(is_superuser=True).exists()


def installation(request):
    # Dès qu'un administrateur existe, cette page n'est plus accessible.
    if administrateur_existe():
        return redirect("/admin/")
    form = PremierAdministrateurForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            if administrateur_existe():
                return redirect("/admin/")
            user = form.save(commit=False)
            user.is_staff = user.is_superuser = True
            user.save()
            groupe = Group.objects.filter(name="Administrateur").first()
            if groupe:
                user.groups.add(groupe)
            JournalActivite.ecrire("creation", user, user, module="utilisateurs",
                                   reference=user.username, motif="Premier administrateur créé en ligne")
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        return redirect("/admin/")
    contexte = {**admin.site.each_context(request), "form": form, "title": "Créer le compte administrateur"}
    return render(request, "core/installation.html", contexte)
