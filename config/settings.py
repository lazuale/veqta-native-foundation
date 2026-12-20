"""Настройки изолированного контура NF, требующего отдельного допуска."""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def required(name):
    """Не подставляет значения рабочего окружения по умолчанию."""
    value = os.environ.get(name, "").strip()
    if not value:
        raise ImproperlyConfigured(f"Missing setting: {name}")
    return value


if required("VEQTA_NF_ENV") != "isolated":
    raise ImproperlyConfigured(
        "Only an explicitly admitted isolated NF target is supported."
    )
SECRET_KEY = required("DJANGO_SECRET_KEY")
if len(SECRET_KEY) < 50 or SECRET_KEY.startswith("django-insecure-"):
    raise ImproperlyConfigured("A unique random secret is required.")
DB_MODE = required("VEQTA_NF_MODE")
if DB_MODE not in {"runtime", "migration"}:
    raise ImproperlyConfigured("Select a dedicated runtime or migration identity.")
DB_USER = "veqta_nf_runtime" if DB_MODE == "runtime" else "veqta_nf_migrator"
DB_PORT = required("DB_PORT")
if (
    required("DB_HOST") != "127.0.0.1"
    or required("DB_NAME") != "veqta_nf"
    or required("DB_USER") != DB_USER
    or not DB_PORT.isdecimal()
    or not 1024 <= int(DB_PORT) <= 65535
    or int(DB_PORT) in {5432, 55439}
):
    raise ImproperlyConfigured(
        "A separate NF PostgreSQL instance and identity are required."
    )

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "veqta_nf",
        "USER": DB_USER,
        "PASSWORD": required("DB_PASSWORD"),
        "HOST": "127.0.0.1",
        "PORT": DB_PORT,
        "CONN_MAX_AGE": 0,
        "TEST": {"NAME": "test_veqta_nf"},
    },
}
DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "testserver"]
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "accounts.apps.AccountsConfig",
    "catalogs.apps.CatalogsConfig",
    "documents.apps.DocumentsConfig",
    "activity.apps.ActivityConfig",
    "personnel.apps.PersonnelConfig",
    "workwear.apps.WorkwearConfig",
]
AUTH_USER_MODEL = "accounts.User"
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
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
            ]
        },
    }
]
WSGI_APPLICATION = "config.wsgi.application"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": f"django.contrib.auth.password_validation.{name}"}
    for name in (
        "UserAttributeSimilarityValidator",
        "MinimumLengthValidator",
        "CommonPasswordValidator",
        "NumericPasswordValidator",
    )
]
LANGUAGE_CODE = "ru"
TIME_ZONE = "Europe/Moscow"
USE_I18N = True
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
# Закрытое локальное хранилище без публичного MEDIA; не допуск сетевого SMB.
MAX_ORIGINAL_BYTES = (
    100 * 1024 * 1024
)  # Лимит кандидата; перед развёртыванием согласовать с прокси.
MEDIA_ROOT = BASE_DIR / "private" / "originals"
if not MEDIA_ROOT.resolve().is_relative_to(BASE_DIR):
    raise ImproperlyConfigured("Private storage must remain inside NF.")
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "login"
SESSION_COOKIE_NAME = "veqta_nf_session"
CSRF_COOKIE_NAME = "veqta_nf_csrf"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"
