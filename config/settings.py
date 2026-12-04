"""
Fleet Manager Pro — configuration Django.

Les valeurs secrètes (clé, base de données) viennent des variables
d'environnement ou du fichier .env (jamais envoyé sur GitHub).
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# --- Lecture simple du fichier .env (sans dépendance externe) -------------
_env_file = BASE_DIR / ".env"
if _env_file.exists():
    for _ligne in _env_file.read_text(encoding="utf-8").splitlines():
        _ligne = _ligne.strip()
        if _ligne and not _ligne.startswith("#") and "=" in _ligne:
            _cle, _val = _ligne.split("=", 1)
            os.environ.setdefault(_cle.strip(), _val.strip())


def env(cle, defaut=None):
    return os.environ.get(cle, defaut)


DEBUG = env("FLEET_DEBUG", "0") == "1"
SECRET_KEY = env("FLEET_SECRET_KEY") or (
    "dev-uniquement-ne-pas-utiliser-en-production" if DEBUG else None
)
if not SECRET_KEY:
    raise RuntimeError(
        "FLEET_SECRET_KEY manquante : ajoutez-la dans le fichier .env du serveur."
    )

ALLOWED_HOSTS = [h.strip() for h in env("FLEET_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h.strip()]
CSRF_TRUSTED_ORIGINS = [f"https://{h}" for h in ALLOWED_HOSTS if h not in ("localhost", "127.0.0.1")]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    # Modules Fleet Manager Pro
    "core",
    "parc",
    "deplacements",
    "carburant",
    "maintenance",
    "evaluations",
    "finances",
    "interface",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.UtilisateurCourantMiddleware",
    "core.middleware.QuestionSecreteObligatoire",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "interface.context.interface",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# --- Base de données ---------------------------------------------------------
# Développement / compte gratuit : SQLite.
# Production (compte payant) : FLEET_DB_ENGINE=mysql ou postgresql + paramètres.
_moteur = env("FLEET_DB_ENGINE", "sqlite")
if _moteur == "sqlite":
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "donnees" / "fleet.sqlite3",
            "OPTIONS": {"timeout": 20},
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": {
                "mysql": "django.db.backends.mysql",
                "postgresql": "django.db.backends.postgresql",
            }[_moteur],
            "NAME": env("FLEET_DB_NAME"),
            "USER": env("FLEET_DB_USER"),
            "PASSWORD": env("FLEET_DB_PASSWORD"),
            "HOST": env("FLEET_DB_HOST"),
            "PORT": env("FLEET_DB_PORT", ""),
            "ATOMIC_REQUESTS": True,
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# --- Paramètres régionaux (cahier des charges §3) ---------------------------
LANGUAGE_CODE = "fr"
TIME_ZONE = "Indian/Antananarivo"
USE_I18N = True
USE_TZ = True
USE_THOUSAND_SEPARATOR = True
THOUSAND_SEPARATOR = " "
DATE_INPUT_FORMATS = ["%d/%m/%Y"]
DATETIME_INPUT_FORMATS = ["%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S"]

DEVISE = "Ar"

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
# En production : noms de fichiers avec empreinte (app.3f2a….css) pour que chaque mise à jour
# soit vue tout de suite par les navigateurs et l'application installée (pas d'ancien cache).
import sys as _sys
if not DEBUG and "test" not in _sys.argv:
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"},
    }

# Documents privés : servis uniquement par une vue qui vérifie les droits.
MEDIA_ROOT = BASE_DIR / "donnees" / "documents"
MEDIA_URL = "/documents/"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "/connexion/"

# --- Sécurité en production --------------------------------------------------
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = "DENY"
    SECURE_HSTS_SECONDS = 31536000
    SECURE_REFERRER_POLICY = "same-origin"
    # La redirection HTTPS est faite par PythonAnywhere (« Force HTTPS »).
    # Sous-domaine pythonanywhere.com : pas de HSTS sur les sous-domaines ni de pré-chargement.
    SILENCED_SYSTEM_CHECKS = ["security.W008", "security.W005", "security.W021"]
SESSION_COOKIE_AGE = 60 * 60 * 8
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
