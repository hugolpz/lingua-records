"""
Django settings for lingua-records, modelled on the lingua-libre app
(lingua-libre/lingualibre/settings.py): values come from config.ini, read with
configparser. See config.ini.sample and docs/files-database.md.
"""

import configparser
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Raw parser: a % in a password or the secret key needs no escaping
config = configparser.RawConfigParser()
if not config.read(BASE_DIR / "config.ini", encoding="utf-8"):
    raise RuntimeError("config.ini not found: copy config.ini.sample to config.ini and fill it")

is_production = config.getboolean("deployment", "production")
is_localhost = config.getboolean("deployment", "localhost")
if not (is_production or is_localhost):
    raise RuntimeError("config.ini: set production or localhost to yes in [deployment]")

SECRET_KEY = config.get("security", "django_secret_key")
if not SECRET_KEY:
    raise RuntimeError("config.ini: [security] django_secret_key is empty")

DEBUG = not is_production

ALLOWED_HOSTS = [
    host.strip()
    for host in config.get("deployment", "allowed_hosts", fallback="localhost,127.0.0.1").split(",")
    if host.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "django_filters",
    "corsheaders",
    "drf_spectacular",
    "records",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    # ETag on GET responses and 304 on conditional requests, for polling dashboards
    "django.middleware.http.ConditionalGetMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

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
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# MariaDB, utf8mb4 (the MySQL backend serves MariaDB too)
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": config.get("database", "name"),
        "USER": config.get("database", "user", fallback=""),
        "PASSWORD": config.get("database", "password", fallback=""),
        "HOST": config.get("database", "host", fallback="localhost"),
        "PORT": config.get("database", "port", fallback=""),
        "OPTIONS": {
            "charset": "utf8mb4",
        },
    }
}
if is_production:
    DATABASES["default"]["OPTIONS"]["init_command"] = "SET sql_mode='STRICT_TRANS_TABLES'"
    # Toolforge: ToolsDB credentials, used when [database] user and password are empty
    DATABASES["default"]["OPTIONS"]["read_default_file"] = os.path.expanduser("~/replica.my.cnf")

# Tests run on SQLite, as in lingua-libre
if "test" in sys.argv:
    DATABASES["default"] = {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "test.sqlite3",
    }

# Collation of the case-sensitive columns (titles, usernames): Commons tells `Paris` from
# `paris`, the default utf8mb4_unicode_ci does not and would merge such titles
BINARY_COLLATION = "BINARY" if DATABASES["default"]["ENGINE"].endswith("sqlite3") else "utf8mb4_bin"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "static"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Public, read-only data: any origin may read it, nothing is written through the API
CORS_ALLOW_ALL_ORIGINS = True
CORS_ALLOW_METHODS = ["GET", "HEAD", "OPTIONS"]
CORS_ALLOW_CREDENTIALS = False

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"]
    + (["rest_framework.renderers.BrowsableAPIRenderer"] if DEBUG else []),
    "DEFAULT_AUTHENTICATION_CLASSES": [],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "DEFAULT_FILTER_BACKENDS": ["django_filters.rest_framework.DjangoFilterBackend"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.AnonRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {"anon": "10000/hour"},
    "UNAUTHENTICATED_USER": None,
    # Errors as {"error": {"code", "info", "param"}} with a real HTTP status
    "EXCEPTION_HANDLER": "records.api.exception_handler",
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Lingua Libre records API",
    "DESCRIPTION": "Read-only metadata of the Lingua Libre recordings on Wikimedia Commons.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
}

# Identifies the sync when it calls Wikimedia APIs
USER_AGENT = "lingua-records/0.1 (https://github.com/hugolpz/lingua-records)"
