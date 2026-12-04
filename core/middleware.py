"""Mémorise l'utilisateur de la requête en cours pour le journal des activités."""
import threading

_local = threading.local()


def utilisateur_courant():
    return getattr(_local, "utilisateur", None)


def ip_courante():
    return getattr(_local, "ip", None)


class UtilisateurCourantMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        _local.utilisateur = getattr(request, "user", None)
        ip = request.META.get("HTTP_X_FORWARDED_FOR", request.META.get("REMOTE_ADDR", ""))
        _local.ip = ip.split(",")[0].strip() or None
        try:
            return self.get_response(request)
        finally:
            _local.utilisateur = None
            _local.ip = None


class QuestionSecreteObligatoire:
    """Tout utilisateur connecté doit définir sa question secrète avant d'utiliser le logiciel."""

    LIBRES = ("/securite/", "/admin/logout", "/deconnexion", "/static/", "/connexion", "/admin/login",
              "/installation", "/mot-de-passe-oublie", "/manifest.webmanifest", "/sw.js", "/hors-ligne", "/societes/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if (user is not None and user.is_authenticated and not request.path.startswith(self.LIBRES)):
            from .models import QuestionSecrete

            if not QuestionSecrete.objects.filter(utilisateur=user).exists():
                from django.shortcuts import redirect
                return redirect("question_secrete")
        return self.get_response(request)
