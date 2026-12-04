"""Accès au logiciel : installation, connexion sécurisée, question secrète, mot de passe oublié."""
from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.db import transaction
from django.shortcuts import redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters

from .forms import IdentifiantForm, NouveauMotDePasseForm, PremierAdministrateurForm, QuestionSecreteForm
from .models import JournalActivite, QuestionSecrete, TentativeConnexion

User = get_user_model()
BACKEND = "django.contrib.auth.backends.ModelBackend"


def administrateur_existe():
    return User.objects.filter(is_superuser=True).exists()


def _ip(request):
    return (request.META.get("HTTP_X_FORWARDED_FOR") or request.META.get("REMOTE_ADDR") or "").split(",")[0].strip()


@sensitive_post_parameters()
@csrf_protect
@never_cache
def installation(request):
    if administrateur_existe():
        return redirect("connexion")
    form = PremierAdministrateurForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            if administrateur_existe():
                return redirect("connexion")
            user = form.save(commit=False)
            user.is_staff = user.is_superuser = True
            user.save()
            groupe = Group.objects.filter(name="Administrateur").first()
            if groupe:
                user.groups.add(groupe)
            form.enregistrer_question(user)
            JournalActivite.ecrire("creation", user, user, module="utilisateurs", reference=user.username,
                                   motif="Premier administrateur créé en ligne")
        login(request, user, backend=BACKEND)
        messages.success(request, f"Bienvenue {user.get_short_name() or user.username} ! Votre compte administrateur est prêt.")
        return redirect("/")
    return render(request, "acces/installation.html", {"form": form})


@sensitive_post_parameters()
@csrf_protect
@never_cache
def connexion(request):
    if not administrateur_existe():
        return redirect("installation")
    suivant = request.POST.get("next") or request.GET.get("next") or "/"
    if not url_has_allowed_host_and_scheme(suivant, {request.get_host()}, require_https=request.is_secure()):
        suivant = "/"
    if request.user.is_authenticated and request.user.is_staff:
        return redirect(suivant)
    erreur, username = "", ""
    if request.method == "POST":
        username = (request.POST.get("username") or "").strip()
        cle_user, cle_ip = f"login:{username.lower()}", f"ip:{_ip(request)}"
        bloque = max(TentativeConnexion.minutes_restantes(cle_user), TentativeConnexion.minutes_restantes(cle_ip))
        if bloque:
            erreur = f"Trop de tentatives. Réessayez dans {bloque} minute{'s' if bloque > 1 else ''}."
        else:
            user = authenticate(request, username=username, password=request.POST.get("password") or "")
            if user is not None and user.is_active and user.is_staff:
                TentativeConnexion.reussite(cle_user)
                TentativeConnexion.reussite(cle_ip)
                login(request, user)
                return redirect(suivant)
            restant = TentativeConnexion.echec(cle_user)
            TentativeConnexion.echec(cle_ip)
            JournalActivite.ecrire("refus", module="authentification", reference=username[:120],
                                   motif="Échec de connexion")
            if user is not None and not user.is_staff:
                erreur = "Ce compte n'a pas encore de rôle. Demandez à l'administrateur de vous en attribuer un."
            elif restant:
                erreur = f"Nom d'utilisateur ou mot de passe incorrect. Encore {restant} essai{'s' if restant > 1 else ''} avant blocage."
            else:
                erreur = f"Trop de tentatives. Compte bloqué {TentativeConnexion.MINUTES_BLOCAGE} minutes."
    return render(request, "acces/connexion.html", {"erreur": erreur, "username": username, "next": suivant})


@sensitive_post_parameters()
@csrf_protect
@never_cache
def mot_de_passe_oublie(request):
    """Étape 1 : nom d'utilisateur. Étape 2 : réponse secrète + nouveau mot de passe."""
    user_id = request.session.get("reinit_user")
    user = User.objects.filter(pk=user_id, is_active=True).first() if user_id else None
    question = QuestionSecrete.objects.filter(utilisateur=user).first() if user else None

    if request.GET.get("recommencer"):
        request.session.pop("reinit_user", None)
        return redirect("mot_de_passe_oublie")

    if not question:
        form = IdentifiantForm(request.POST or None)
        if request.method == "POST" and form.is_valid():
            cible = User.objects.filter(username__iexact=form.cleaned_data["username"].strip(), is_active=True).first()
            q = QuestionSecrete.objects.filter(utilisateur=cible).first() if cible else None
            if q:
                request.session["reinit_user"] = cible.pk
                return redirect("mot_de_passe_oublie")
            messages.error(request, "Réinitialisation en ligne impossible pour ce compte. "
                                    "Demandez à l'administrateur de vous donner un nouveau mot de passe.")
        return render(request, "acces/oubli_etape1.html", {"form": form})

    cle = f"question:{user.pk}"
    form = NouveauMotDePasseForm(user, request.POST or None)
    bloque = TentativeConnexion.minutes_restantes(cle)
    if request.method == "POST" and not bloque and form.is_valid():
        if question.verifier(form.cleaned_data["reponse"]):
            TentativeConnexion.reussite(cle)
            user.set_password(form.cleaned_data["password1"])
            user.save()
            request.session.pop("reinit_user", None)
            JournalActivite.ecrire("modification", user, user, module="authentification", reference=user.username,
                                   motif="Mot de passe réinitialisé par question secrète")
            messages.success(request, "Mot de passe changé. Vous pouvez vous connecter.")
            return redirect("connexion")
        restant = TentativeConnexion.echec(cle)
        JournalActivite.ecrire("refus", user, module="authentification", reference=user.username,
                               motif="Mauvaise réponse à la question secrète")
        form.add_error("reponse", f"Réponse incorrecte. Encore {restant} essai{'s' if restant > 1 else ''}." if restant
                       else "Réponse incorrecte. Réinitialisation bloquée 15 minutes.")
        bloque = TentativeConnexion.minutes_restantes(cle)
    return render(request, "acces/oubli_etape2.html",
                  {"form": form, "question": question.question, "username": user.username, "bloque": bloque})


@login_required(login_url="connexion")
@sensitive_post_parameters()
@never_cache
def question_secrete(request):
    actuelle = QuestionSecrete.objects.filter(utilisateur=request.user).first()
    form = QuestionSecreteForm(request.user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        form.enregistrer_question(request.user)
        update_session_auth_hash(request, request.user)
        JournalActivite.ecrire("modification", request.user, request.user, module="authentification",
                               reference=request.user.username, motif="Question secrète définie")
        messages.success(request, "Question secrète enregistrée.")
        return redirect("/")
    return render(request, "acces/question_secrete.html", {"form": form, "actuelle": actuelle})


@login_required(login_url="connexion")
@sensitive_post_parameters()
@never_cache
def changer_mot_de_passe(request):
    from django.contrib.auth.forms import PasswordChangeForm

    form = PasswordChangeForm(request.user, request.POST or None)
    form.fields["old_password"].label = "Mot de passe actuel"
    form.fields["new_password1"].label = "Nouveau mot de passe"
    form.fields["new_password2"].label = "Confirmez le nouveau mot de passe"
    if request.method == "POST" and form.is_valid():
        form.save()
        update_session_auth_hash(request, form.user)
        JournalActivite.ecrire("modification", request.user, request.user, module="authentification",
                               reference=request.user.username, motif="Mot de passe changé")
        messages.success(request, "Mot de passe changé.")
        return redirect("/")
    return render(request, "acces/mot_de_passe.html", {"form": form})
