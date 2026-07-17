import os
from pathlib import Path

from dotenv import dotenv_values

from config.secret_key import load_or_create_secret_key


BASE_DIR = Path(__file__).resolve().parent.parent
DATABASE_PATH = BASE_DIR / ".workshop" / "django.sqlite3"
DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
_secret_environment = {**dotenv_values(BASE_DIR / ".env"), **os.environ}
SECRET_KEY = load_or_create_secret_key(BASE_DIR, _secret_environment)
DEBUG = True
ALLOWED_HOSTS = ["127.0.0.1", "localhost", "testserver", ".ts.net"]
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "portfolio",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
]
ROOT_URLCONF = "config.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
    }
]
WSGI_APPLICATION = "config.wsgi.application"
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DATABASE_PATH,
    }
}
SESSION_ENGINE = "django.contrib.sessions.backends.signed_cookies"
STATIC_URL = "static/"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
