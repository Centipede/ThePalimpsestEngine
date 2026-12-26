"""
Django settings for the Palimpsest service.

One env-driven file. The previous backend also had a single settings.py and that
was fine; what was not fine was how it read its environment, so see service/env.py
for the readers and the two specific bugs they prevent.

Nothing here loads a dotenv file. Docker compose passes the environment in via
env_file, and that is the only source.
"""

from pathlib import Path

from service import env

BASE_DIR = Path(__file__).resolve().parent.parent

# --- core -------------------------------------------------------------------

DEBUG = env.flag("DJANGO_DEBUG", default=False)

# No fallback. A container with no SECRET_KEY must fail to boot rather than run
# on a predictable default that could outlive someone's attention.
SECRET_KEY = env.text("DJANGO_SECRET_KEY") if DEBUG else env.required("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    SECRET_KEY = "insecure-debug-only-key-do-not-use-outside-debug"

# Explicit, never ['*']. nginx is in front, so this is the host the browser used.
ALLOWED_HOSTS = env.comma_list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])

# Required for the admin to accept a login through a reverse proxy on a
# non-standard port. Must be the exact scheme+host+port the browser used -- this
# is the single most common first-hour failure of this setup.
CSRF_TRUSTED_ORIGINS = env.comma_list("DJANGO_CSRF_TRUSTED_ORIGINS")

ROOT_URLCONF = "service.urls"
WSGI_APPLICATION = "service.wsgi.application"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

PALIMPSEST_REVISION = env.text("PALIMPSEST_REVISION", default="")

# --- which database, and whether migrations are allowed ---------------------
#
# See Documentation/Planning/BackendMigration.md section 2. In 'shared' mode we
# are pointed at the old production database, which the old Django still owns.

DB_MODE_OWN = "own"
DB_MODE_SHARED = "shared"

PALIMPSEST_DB_MODE = env.text("PALIMPSEST_DB_MODE", default=DB_MODE_OWN).strip().lower()
if PALIMPSEST_DB_MODE not in (DB_MODE_OWN, DB_MODE_SHARED):
    raise env.ImproperEnvironment(
        f"PALIMPSEST_DB_MODE={PALIMPSEST_DB_MODE!r} must be "
        f"{DB_MODE_OWN!r} or {DB_MODE_SHARED!r}."
    )

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env.required("POSTGRES_DB"),
        "USER": env.required("POSTGRES_USER"),
        "PASSWORD": env.required("POSTGRES_PASSWORD"),
        "HOST": env.required("POSTGRES_HOST"),
        "PORT": env.number("POSTGRES_PORT", 5432),
        "CONN_MAX_AGE": env.number("POSTGRES_CONN_MAX_AGE", 60),
    }
}

# --- applications -----------------------------------------------------------

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "corsheaders",
    "rest_framework",
    "rest_framework.authtoken",
    "django_ltree",
    # Carries no models. It is installed so that Django finds the `migrate`
    # override in service/management/commands/, which refuses to run against the
    # old production database -- see that file for why a database router was the
    # wrong tool for this.
    "service",
    "vault",
    "study",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    # Must precede CommonMiddleware.
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "service.middleware.BackendIdentityMiddleware",
]

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]
        },
    }
]

# No custom user model, deliberately: in shared mode the production auth_user and
# authtoken_token tables must keep working, and a token already issued by the old
# server continuing to authenticate here is the best proof that mode is correct.
# Code uses get_user_model(); model fields would use settings.AUTH_USER_MODEL.
# See Documentation/Planning/BackendMigration.md section 4.

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# --- API --------------------------------------------------------------------

REST_FRAMEWORK = {
    # Token only, matching the old server: apiFetch sends `Authorization: Token <t>`
    # and nothing in the Vue app uses a session. SessionAuthentication is added in
    # debug so the browsable API is usable from a logged-in browser.
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.TokenAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    # PAGE_SIZE is deliberately unset. LimitOffsetPagination then has
    # default_limit = None, so paginate_queryset() returns None when the request
    # carries no ?limit= and the response is a BARE JSON ARRAY -- which is the old
    # contract that stores/library.ts depends on (it assigns res.json() straight
    # to this.books). Passing ?limit= opts into a {count, results} envelope, which
    # readPage() in src/api/http.ts already handles.
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.LimitOffsetPagination",
}

if DEBUG:
    REST_FRAMEWORK["DEFAULT_AUTHENTICATION_CLASSES"].append(
        "rest_framework.authentication.SessionAuthentication"
    )

# The Vite dev server's origin. Same-origin in production, since nginx serves
# both the built app and the API.
CORS_ALLOWED_ORIGINS = env.comma_list(
    "DJANGO_CORS_ALLOWED_ORIGINS", default=["http://localhost:5174"]
)
CORS_ALLOW_CREDENTIALS = True

# --- model providers --------------------------------------------------------
#
# Read here so that `docker/env/django.secrets.env` -- the layer compose adds
# only if it exists -- has somewhere to arrive, and so that nothing else in the
# codebase reads os.environ for a key. Absent is the normal state of this
# repository and a real answer: the endpoints that need a model refuse with 501
# and say so. Nothing falls back, and no default is a working key.
#
# These are read but not yet used. ConverseCorpusView and AskCorpusView are the
# first consumers; until they exist, service/providers.py is what reports
# whether a key arrived.

PALIMPSEST_PROVIDER_KEYS = {
    "anthropic": env.text("ANTHROPIC_API_KEY", default="").strip(),
    "openai": env.text("OPENAI_API_KEY", default="").strip(),
}

#: Which environment layer compose selected, for the env report. Compose picks
#: the file; the container only learns the name if we pass it, so this is set in
#: docker/env/django.env rather than inferred.
PALIMPSEST_ENV = env.text("PALIMPSEST_ENV", default="development")

# --- static and media -------------------------------------------------------
#
# NOT /static/: the Vue build is served at / by nginx, and Apps/Palimpsest/static
# is the Vite output directory. Django's own collected assets (admin CSS, the DRF
# browsable API) would collide with both under that name.

STATIC_URL = "/django-static/"
STATIC_ROOT = env.text("DJANGO_STATIC_ROOT", default="/srv/django-static")

MEDIA_URL = "/media/"
MEDIA_ROOT = env.text("DJANGO_MEDIA_ROOT", default="/srv/media")

# --- i18n -------------------------------------------------------------------

LANGUAGE_CODE = "en-us"
TIME_ZONE = env.text("DJANGO_TIME_ZONE", default="UTC")
USE_I18N = True
USE_TZ = True

# --- logging ----------------------------------------------------------------
#
# The old project had none (it was commented out), which made container logs
# much less useful than they should have been.

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "plain": {"format": "{levelname} {asctime} {name} {message}", "style": "{"},
    },
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "plain"},
    },
    "root": {"handlers": ["console"], "level": env.text("DJANGO_LOG_LEVEL", "INFO")},
    "loggers": {
        "django.db.backends": {"level": "INFO", "handlers": ["console"], "propagate": False},
        # The provider SDK and its HTTP stack set their own loggers to DEBUG, and
        # `root` cannot hold them back: a logger's own level decides whether a
        # record is created at all, and root's handler then emits whatever
        # arrives. Unpinned, one model call writes a dozen lines -- including the
        # response's `Set-Cookie` header -- and the runner makes a call a second.
        **{
            name: {"level": "WARNING", "handlers": ["console"], "propagate": False}
            for name in ("openai", "httpx", "httpcore", "httpx2", "httpcore2")
        },
    },
}
