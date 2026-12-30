"""Настройки изолированного контура NF, требующего отдельного допуска."""

import os
import re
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
DB_USER = "veqta_dev_runtime" if DB_MODE == "runtime" else "veqta_dev_migrator"
DB_PORT = required("DB_PORT")
if (
    required("DB_HOST") != "127.0.0.1"
    or required("DB_NAME") != "veqta_dev"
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
        "NAME": "veqta_dev",
        "USER": DB_USER,
        "PASSWORD": required("DB_PASSWORD"),
        "HOST": "127.0.0.1",
        "PORT": DB_PORT,
        "CONN_MAX_AGE": 0,
        "TEST": {"NAME": "test_veqta_dev"},
    },
}
DEBUG = False
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "testserver"]
INSTALLED_APPS = [
    "config.admin.VeqtaAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.postgres",
    "accounts.apps.AccountsConfig",
    "catalogs.apps.CatalogsConfig",
    "documents.apps.DocumentsConfig",
    "activity.apps.ActivityConfig",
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
)  # Лимит одного оригинала; ограничение прокси на весь HTTP-запрос задаётся отдельно.
MEDIA_ROOT = BASE_DIR / "private" / "originals"
if not MEDIA_ROOT.resolve().is_relative_to(BASE_DIR):
    raise ImproperlyConfigured("Private storage must remain inside NF.")
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "login"
SESSION_COOKIE_NAME = "veqta_dev_session"
CSRF_COOKIE_NAME = "veqta_dev_csrf"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
X_FRAME_OPTIONS = "DENY"

# Профиль HTTPS отдельно от выбора физической БД. Ограничения NF выше
# обязательны в обоих профилях, в том числе при промышленной репетиции.
PROFILE = os.environ.get("VEQTA_NF_PROFILE", "isolated")
if PROFILE not in {"isolated", "production"}:
    raise ImproperlyConfigured("Unknown NF configuration profile.")
if PROFILE == "production":
    host = required("VEQTA_NF_HOST")
    if (
        not re.fullmatch(
            r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?"
            r"(?:\.[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?)+",
            host,
        )
        or len(host) > 253
    ):
        raise ImproperlyConfigured("A single explicit NF DNS name is required.")
    ALLOWED_HOSTS = [host]
    MEDIA_ROOT = Path(required("VEQTA_NF_ORIGINALS"))
    if (
        not MEDIA_ROOT.is_absolute()
        or MEDIA_ROOT.resolve() != MEDIA_ROOT
        or not MEDIA_ROOT.is_dir()
        or MEDIA_ROOT.is_relative_to(BASE_DIR)
        or BASE_DIR.is_relative_to(MEDIA_ROOT)
        or MEDIA_ROOT.stat().st_mode & 0o077
    ):
        raise ImproperlyConfigured(
            "Use a dedicated existing private originals directory outside the release."
        )
    seconds = required("VEQTA_NF_HSTS_SECONDS")
    if not seconds.isdecimal() or not 1 <= int(seconds) <= 31536000:
        raise ImproperlyConfigured("Select an explicit positive HSTS duration.")
    SECURE_HSTS_SECONDS = int(seconds)
    SECURE_SSL_REDIRECT = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    FILE_UPLOAD_PERMISSIONS = 0o600
    FILE_UPLOAD_DIRECTORY_PERMISSIONS = 0o700
    # Сборка релиза неизменяема; обновлённые ресурсы получают новый ключ кеша браузера.
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "shared.staticfiles.VersionedStaticFilesStorage"},
    }
