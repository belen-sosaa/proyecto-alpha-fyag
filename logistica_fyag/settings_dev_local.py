import os
from pathlib import Path

os.environ.setdefault("DJANGO_SECRET_KEY", "local-only-development-key")
os.environ.setdefault("DB_NAME", "unused-local-db")
os.environ.setdefault("DB_USER", "unused-local-user")
os.environ.setdefault("DB_PASSWORD", "unused-local-password")
os.environ.setdefault("DB_HOST", "127.0.0.1")
os.environ.setdefault("MONGO_URI", "mongodb://127.0.0.1:27017")
os.environ.setdefault("MONGO_DB_NAME", "fyag_dev_local")

from .settings_pruebas import *  # noqa: F401,F403

DEBUG = True
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": Path(__file__).resolve().parent.parent / "db_dev_local.sqlite3",
    }
}
MONGO_URI = os.environ.get("MONGO_URI", "mongodb://127.0.0.1:27017")
MONGO_DB_NAME = os.environ.get("MONGO_DB_NAME", "fyag_dev_local")
