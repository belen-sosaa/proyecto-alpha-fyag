import os

from django.core.exceptions import ImproperlyConfigured

from .settings import *  # noqa: F401,F403


ENVIRONMENT = "staging"
DEBUG = os.environ.get("DJANGO_DEBUG", "").strip().lower() in {"1", "true", "yes", "on"}
ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get(
        "DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1",
    ).split(",")
    if host.strip()
]
if not ALLOWED_HOSTS:
    ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
if "*" in ALLOWED_HOSTS:
    raise ImproperlyConfigured("DJANGO_ALLOWED_HOSTS no puede incluir '*'.")
CSRF_TRUSTED_ORIGINS = [
    "https://*.lhr.life",
    "https://*.devtunnels.ms",
    "https://*.onrender.com",
]
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

if not all(os.environ.get(name) for name in (
    "DB_NAME",
    "DB_USER",
    "DB_PASSWORD",
    "DB_HOST",
)):
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db_staging.sqlite3",
        }
    }
