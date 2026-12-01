from django.core.management.base import BaseCommand, CommandError

from apps.bodega.respaldo import procesar_envios_cardex


class Command(BaseCommand):
    help = "Envía a MongoDB los movimientos de Cardex pendientes y programa el reintento de los fallidos."

    def add_arguments(self, parser):
        parser.add_argument("--limite", type=int, default=20)

    def handle(self, *args, **options):
        limite = options["limite"]
        if limite < 1:
            raise CommandError("El límite debe ser positivo.")
        enviados, fallidos = procesar_envios_cardex(limite)
        self.stdout.write(f"Enviados: {enviados}. Pendientes de reintento en este lote: {fallidos}.")
        if fallidos:
            raise CommandError("MongoDB no confirmó todos los envíos. Quedaron guardados para reintentar.")
