import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BASE_DIR.parent / ".env")


def values(name):
    return [item.strip() for item in os.getenv(name, "").split(",") if item.strip()]


MODE = os.getenv("POSTUP_MODE", "development")
if MODE not in ("development", "production"):
    raise ImproperlyConfigured("POSTUP_MODE must be development or production")
PRODUCTION = MODE == "production"
if os.getenv("RENDER") == "true" and not PRODUCTION:
    raise ImproperlyConfigured("Render requires production mode")
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY") or ("" if PRODUCTION else "postup-loopback-development-only-do-not-deploy")
ALLOWED_HOSTS = values("POSTUP_ALLOWED_HOSTS") if PRODUCTION else ["127.0.0.1", "localhost"]
RENDER_HOST = os.getenv("RENDER_EXTERNAL_HOSTNAME") if PRODUCTION and os.getenv("RENDER") == "true" else None
if RENDER_HOST:
    ALLOWED_HOSTS.append(RENDER_HOST)
SERVE_WEB = os.getenv("POSTUP_SERVE_WEB") == "1"
CSRF_TRUSTED_ORIGINS = values("POSTUP_TRUSTED_ORIGINS")
TRUSTED_PROXY_IPS = values("POSTUP_TRUSTED_PROXY_IPS") if PRODUCTION else []
DEBUG = False

database_url = os.getenv("POSTUP_DATABASE_URL")
if database_url:
    from psycopg import ProgrammingError
    from psycopg.conninfo import conninfo_to_dict

    if not database_url.startswith(("postgresql://", "postgres://")):
        raise ImproperlyConfigured("POSTUP_DATABASE_URL requires a PostgreSQL URL")
    try:
        parameters = conninfo_to_dict(database_url)
        database = {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": parameters.pop("dbname"),
            "HOST": parameters.pop("host"),
            "USER": parameters.pop("user"),
            "PORT": parameters.pop("port", "5432"),
            "PASSWORD": parameters.pop("password", ""),
        }
    except (ValueError, KeyError, ProgrammingError):
        raise ImproperlyConfigured("Invalid POSTUP_DATABASE_URL") from None
    parameters.setdefault("sslmode", "verify-full" if PRODUCTION else "prefer")
    if PRODUCTION and parameters["sslmode"] != "verify-full":
        raise ImproperlyConfigured("Production PostgreSQL requires sslmode=verify-full")
    DATABASES = {"default": {**database, "OPTIONS": parameters}}
elif os.getenv("POSTUP_DB_NAME"):
    sslmode = os.getenv("POSTUP_DB_SSLMODE") or ("verify-full" if PRODUCTION else "prefer")
    if PRODUCTION and sslmode != "verify-full":
        raise ImproperlyConfigured("Production PostgreSQL requires sslmode=verify-full")
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ["POSTUP_DB_NAME"],
        "USER": os.environ["POSTUP_DB_USER"],
        "PASSWORD": os.environ["POSTUP_DB_PASSWORD"],
        "HOST": os.getenv("POSTUP_DB_HOST", "127.0.0.1"),
        "PORT": os.getenv("POSTUP_DB_PORT", "5432"),
        "OPTIONS": {"sslmode": sslmode},
    }}
elif PRODUCTION:
    raise ImproperlyConfigured("Production requires PostgreSQL")
else:
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.getenv("POSTUP_SQLITE_PATH", BASE_DIR / "db.sqlite3"),
        "OPTIONS": {"transaction_mode": "IMMEDIATE"},
    }}

if not PRODUCTION and DATABASES["default"].get("HOST", "") not in ("127.0.0.1", "::1", "localhost", ""):
    raise ImproperlyConfigured("Remote PostgreSQL requires production settings")
if PRODUCTION:
    DATABASES["default"]["OPTIONS"].setdefault("sslrootcert", "system")
    if len(SECRET_KEY) < 50 or not ALLOWED_HOSTS or any("*" in host or host.startswith(".") for host in ALLOWED_HOSTS):
        raise ImproperlyConfigured("Set a strong DJANGO_SECRET_KEY and explicit POSTUP_ALLOWED_HOSTS")
    if any("*" in origin or not origin.startswith("https://") for origin in CSRF_TRUSTED_ORIGINS):
        raise ImproperlyConfigured("POSTUP_TRUSTED_ORIGINS requires explicit HTTPS origins")

LOCAL_ANALYSIS_DEMO = os.getenv("POSTUP_LOCAL_ANALYSIS_DEMO") == "1"
# Demo data and deployment capabilities must never share an activation flag.
LOCAL_ANALYSIS_RELEASE = "1.0.1" if PRODUCTION else os.getenv("POSTUP_LOCAL_ANALYSIS_RELEASE", "0.7.0")
LOCAL_ANALYSIS_HTTPS = PRODUCTION and os.getenv("POSTUP_DISABLE_LOCAL_ANALYSIS") != "1"
if LOCAL_ANALYSIS_DEMO:
    if LOCAL_ANALYSIS_RELEASE not in ("0.7.0", "0.8.0", "0.8-rc2", "0.8-rc3", "0.8.1", "0.9.0", "0.9.1", "1.0.0", "1.0.1"):
        raise ImproperlyConfigured("Unknown local analysis demo release")
    QA_ANALYSIS_DIR = (BASE_DIR.parent / ".qa" / LOCAL_ANALYSIS_RELEASE).resolve()
    database = DATABASES["default"]
    if (PRODUCTION or database["ENGINE"] != "django.db.backends.sqlite3"
            or Path(database["NAME"]).resolve().parent != QA_ANALYSIS_DIR):
        raise ImproperlyConfigured("Local analysis demo requires the isolated SQLite database")

ROOT_URLCONF = "postup.urls"
WSGI_APPLICATION = "postup.wsgi.application"
INSTALLED_APPS = [
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles", "postup",
]
MIDDLEWARE = [
    "postup.middleware.TrustedProxy",
    "django.middleware.security.SecurityMiddleware",
    "postup.middleware.ApiHeaders",
    "postup.security.SignedSessionCookie",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "postup.security.AccessControl",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
if SERVE_WEB:
    MIDDLEWARE.insert(3, "whitenoise.middleware.WhiteNoiseMiddleware")
    WHITENOISE_ROOT = QA_ANALYSIS_DIR / "web" if LOCAL_ANALYSIS_DEMO else BASE_DIR.parent / "dist"
    if LOCAL_ANALYSIS_DEMO and LOCAL_ANALYSIS_RELEASE in ("1.0.0", "1.0.1") and os.getenv("POSTUP_QA_REFRESH") == "1":
        WHITENOISE_ROOT = QA_ANALYSIS_DIR / "release" / "web"
    WHITENOISE_ALLOW_ALL_ORIGINS = False
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
    ]},
}]
AUTH_USER_MODEL = "postup.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
     "OPTIONS": {"user_attributes": ["username", "full_name"]}},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LANGUAGE_CODE = "uk"
TIME_ZONE = "Europe/Kyiv"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DATA_UPLOAD_MAX_MEMORY_SIZE = 64 * 1024
DATA_UPLOAD_MAX_NUMBER_FILES = 1
FILE_UPLOAD_MAX_MEMORY_SIZE = 512 * 1024


def positive_setting(name, default, maximum):
    try:
        value = int(os.getenv(name) or default)
    except ValueError:
        value = 0
    if not 1 <= value <= maximum:
        raise ImproperlyConfigured(f"{name} must be between 1 and {maximum}")
    return value


ATTACHMENT_BYTES = positive_setting("POSTUP_ATTACHMENT_MB", 10, 10) * 1024**2
ATTACHMENT_COUNT = positive_setting("POSTUP_ATTACHMENT_COUNT", 3, 10)
ATTACHMENT_QUOTA = positive_setting("POSTUP_ATTACHMENT_QUOTA_MB", 100, 1024) * 1024**2
ATTACHMENT_PIXELS = positive_setting("POSTUP_ATTACHMENT_PIXELS", 12_000_000, 16_000_000)
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"discard": {"class": "logging.NullHandler"}},
    "loggers": {"pypdf": {"handlers": ["discard"], "propagate": False}},
}

SESSION_COOKIE_NAME = "postup_session"
SESSION_COOKIE_AGE = 12 * 60 * 60
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = PRODUCTION
CSRF_USE_SESSIONS = True
CSRF_FAILURE_VIEW = "postup.middleware.csrf_failure"
SECURE_SSL_REDIRECT = PRODUCTION
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https") if TRUSTED_PROXY_IPS else None
SECURE_HSTS_SECONDS = 31536000 if PRODUCTION else 0
SECURE_REFERRER_POLICY = "same-origin"

# Use a dedicated keyring, independent of cookie signing and of backup identities.
FIELD_KEYS = os.getenv("POSTUP_FIELD_KEYS", "")
if not FIELD_KEYS:
    if PRODUCTION:
        raise ImproperlyConfigured("POSTUP_FIELD_KEYS required in production")
    import base64
    # Development only. Persist locally so test servers survive restarts.
    path = BASE_DIR.parent / ".qa" / "dev-field-key"
    path.parent.mkdir(exist_ok=True)
    if not path.exists():
        try:
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as output:
                output.write("dev:" + base64.b64encode(os.urandom(32)).decode())
        except FileExistsError:
            pass
    FIELD_KEYS = path.read_text().strip()
if PRODUCTION and any(item.startswith("dev:") for item in FIELD_KEYS.split(",")):
    raise ImproperlyConfigured("Development key forbidden in production")
REQUIRE_STAFF_MFA = PRODUCTION or os.getenv("POSTUP_REQUIRE_STAFF_MFA") == "1"
SIGN_SESSION_COOKIE = PRODUCTION or os.getenv("POSTUP_SIGN_COOKIE") == "1"
