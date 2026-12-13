"""
Réglages Django du dashboard délinquance.

Les données sont lues dans une base DuckDB en lecture seule : Django n'utilise
aucune base relationnelle (ni modèles, ni sessions, ni authentification).

Variables d'environnement :
    DJANGO_DEBUG=1              mode développement (jamais en production)
    DJANGO_SECRET_KEY=...       clé secrète (sinon lue ou créée dans .secret_key)
    DJANGO_ALLOWED_HOSTS=a,b    noms d'hôte acceptés (défaut : 127.0.0.1,localhost)
    DJANGO_HTTPS=1              site servi en HTTPS : redirection, cookies sécurisés, HSTS
    DJANGO_DERRIERE_PROXY=1     faire confiance à X-Forwarded-Proto (proxy HTTPS en frontal)
    DELINQUANCE_DUCKDB=chemin   base DuckDB (défaut : DATAS/DUCKDB/delinquance.duckdb)
    DELINQUANCE_VERIFIER_DATAGOUV=0   désactive la vérification de fraîcheur auprès de data.gouv.fr
    DELINQUANCE_EXPLORATEUR=0   désactive l'explorateur de tables
"""

import os
import secrets
from pathlib import Path

from django.utils.csp import CSP

BASE_DIR = Path(__file__).resolve().parent.parent


def env_bool(nom, defaut=False):
    valeur = os.environ.get(nom)
    if valeur is None:
        return defaut
    return valeur.strip().lower() in ("1", "true", "oui", "yes", "on")


def env_liste(nom, defaut):
    return [v.strip() for v in os.environ.get(nom, defaut).split(",") if v.strip()]


def lire_cle_secrete():
    """Clé fournie par l'environnement, sinon conservée dans .secret_key (droits 600)"""
    cle = os.environ.get("DJANGO_SECRET_KEY")
    if cle:
        return cle
    fichier = BASE_DIR / ".secret_key"
    if fichier.exists():
        return fichier.read_text().strip()
    cle = secrets.token_urlsafe(64)
    descripteur = os.open(fichier, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descripteur, "w") as f:
        f.write(cle)
    return cle


DEBUG = env_bool("DJANGO_DEBUG")
SECRET_KEY = lire_cle_secrete()
# Vérification de l'en-tête Host : protège aussi contre le DNS rebinding
ALLOWED_HOSTS = env_liste("DJANGO_ALLOWED_HOSTS", "127.0.0.1,localhost")

INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "donnees",
    "tableau",
    "explorateur",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "config.middleware.EntetesSecuriteMiddleware",
    "config.middleware.LimiteDebitMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "config.context_processors.application",
            ],
        },
    },
]

# Aucune base relationnelle : les données sont dans DuckDB (module donnees.base)
DATABASES = {}

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        "LOCATION": "delinquance",
    }
}

LANGUAGE_CODE = "fr-fr"
TIME_ZONE = "Europe/Paris"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
# WhiteNoise sert les fichiers statiques sans collectstatic (application locale)
WHITENOISE_USE_FINDERS = True
WHITENOISE_AUTOREFRESH = DEBUG

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# Sécurité
# ---------------------------------------------------------------------------

# Taille des requêtes : 64 Ko suffisent largement pour les filtres de l'explorateur
DATA_UPLOAD_MAX_MEMORY_SIZE = 64 * 1024
DATA_UPLOAD_MAX_NUMBER_FIELDS = 400

SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

CSRF_COOKIE_HTTPONLY = True     # le jeton est lu dans la page, pas dans le cookie
CSRF_COOKIE_SAMESITE = "Strict"
CSRF_FAILURE_VIEW = "tableau.views.echec_csrf"

# Thèmes visuels (static/css/themes.css) : liste fermée ; thème par défaut : « Scène de crime »
THEMES = [
    ("clair", "Clair"),
    ("dossier", "Dossier d'enquête"),
    ("commandement", "Salle de commandement"),
    ("institutionnel", "Bleu institutionnel"),
    ("scene", "Scène de crime"),
]
THEME_PAR_DEFAUT = os.environ.get("DELINQUANCE_THEME", "scene")
THEME_COOKIE = "theme"

# Version de l'application (fichier VERSION, repris dans les étiquettes git « vX.Y.Z »)
VERSION = (BASE_DIR / "VERSION").read_text(encoding="utf-8").strip()

if env_bool("DJANGO_HTTPS"):
    SECURE_SSL_REDIRECT = True
    CSRF_COOKIE_SECURE = True
    SESSION_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    CSRF_TRUSTED_ORIGINS = [f"https://{h}" for h in ALLOWED_HOSTS if not h.startswith(".")]
if env_bool("DJANGO_DERRIERE_PROXY"):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Content Security Policy stricte : aucun script ni style en ligne, aucune ressource externe.
# Les graphiques Vega utilisent l'interpréteur d'expressions (pas d'eval).
SECURE_CSP = {
    "default-src": [CSP.NONE],
    "script-src": [CSP.SELF],
    "style-src": [CSP.SELF],
    "img-src": [CSP.SELF, "data:"],
    "font-src": [CSP.SELF],
    "connect-src": [CSP.SELF],
    "form-action": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
    "base-uri": [CSP.NONE],
}

# Limites de débit par adresse IP : préfixe d'URL -> (requêtes, fenêtre en secondes)
LIMITES_DEBIT = {
    "/export.csv": (5, 60),
    "/api/": (120, 60),
    "/explorateur/api/": (240, 60),
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"simple": {"format": "%(asctime)s %(levelname)s %(name)s : %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "simple"}},
    "root": {"handlers": ["console"], "level": "INFO"},
    "loggers": {"django": {"handlers": ["console"], "level": "WARNING", "propagate": False}},
}

# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------

DUCKDB_FILE = Path(os.environ.get("DELINQUANCE_DUCKDB", BASE_DIR / "DATAS" / "DUCKDB" / "delinquance.duckdb"))
DUCKDB_MEMORY_LIMIT = os.environ.get("DELINQUANCE_DUCKDB_MEMOIRE", "2GB")
DUCKDB_THREADS = int(os.environ.get("DELINQUANCE_DUCKDB_THREADS", "4"))
DUCKDB_TIMEOUT = 20          # secondes par requête
DUCKDB_TIMEOUT_EXPORT = 300  # secondes pour un export complet

EXPORT_MAX_LIGNES = 1_000_000
EXPORTS_SIMULTANES = 2

DEPARTEMENTS_GEOJSON = BASE_DIR / "DATAS" / "departements_france.geojson"

DATAGOUV_API = "https://www.data.gouv.fr/api/1"
DATAGOUV_DATASET_ID = "621df2954fa5a3b5a023e23c"
DATAGOUV_VERIFIER = env_bool("DELINQUANCE_VERIFIER_DATAGOUV", True)

EXPLORATEUR_ACTIF = env_bool("DELINQUANCE_EXPLORATEUR", True)
