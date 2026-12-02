from django.core.management.base import BaseCommand, CommandError

from apps.bodega.respaldo import procesar_envios_cardex


# Punto de entrada de manage.py para ejecutar procesar cardex mongo.
class Command(BaseCommand):
    help = "Envía a MongoDB los movimientos de Cardex pendientes y programa el reintento de los fallidos."

    # Define las opciones de consola admitidas por el comando y sus valores predeterminados.
    def add_arguments(self, parser):
        parser.add_argument("--limite", type=int, default=20)

    # Ejecuta procesar cardex mongo y comunica el resultado al operador.
    def handle(self, *args, **options):
        limite = options["limite"]
        if limite < 1:
            raise CommandError("El límite debe ser positivo.")
        enviados, fallidos = procesar_envios_cardex(limite)
        self.stdout.write(f"Enviados: {enviados}. Pendientes de reintento en este lote: {fallidos}.")
        if fallidos:
            raise CommandError("MongoDB no confirmó todos los envíos. Quedaron guardados para reintentar.")
