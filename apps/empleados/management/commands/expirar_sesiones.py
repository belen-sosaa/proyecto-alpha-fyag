from datetime import timedelta
from django.conf import settings
from django.core.management.base import BaseCommand
from django.utils import timezone
from apps.empleados.models import ActividadSesion
from apps.empleados.sesiones import comprobar


# Punto de entrada de manage.py para ejecutar expirar sesiones.
class Command(BaseCommand):
    help = "Registra una sola vez las sesiones vencidas, incluso sin navegador conectado."

    # Ejecuta expirar sesiones y comunica el resultado al operador.
    def handle(self, *args, **options):
        limite = timezone.now() - timedelta(seconds=settings.SESSION_IDLE_TIMEOUT)
        claves = ActividadSesion.objects.filter(cerrada=False, ultima_actividad__lte=limite).values_list("pk", flat=True)
        total = 0
        for clave in claves.iterator():
            try:
                total += comprobar(clave).cerrada
            except ActividadSesion.DoesNotExist:
                continue
        self.stdout.write(f"Sesiones vencidas procesadas: {total}")
