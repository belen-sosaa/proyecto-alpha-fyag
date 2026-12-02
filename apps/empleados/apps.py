from django.apps import AppConfig


# Registra la aplicacion y sus metadatos dentro del proyecto Django.
class EmpleadosConfig(AppConfig):
    name = "apps.empleados"
    # Mantiene las tablas y la migración ya registradas con este identificador.
    label = "rrhh"
    verbose_name = "Empleados"

    # Registra los receptores de senales de autenticacion cuando Django inicializa la aplicacion.
    def ready(self):
        from . import sesiones  # noqa: F401
