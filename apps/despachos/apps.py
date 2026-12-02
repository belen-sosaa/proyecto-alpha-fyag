from django.apps import AppConfig


# Registra la aplicacion y sus metadatos dentro del proyecto Django.
class DespachosConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.despachos"
