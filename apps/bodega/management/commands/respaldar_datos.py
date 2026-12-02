import json
import os
import re
import shutil
import subprocess
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from django.utils import timezone


# Punto de entrada de manage.py para ejecutar respaldar datos.
class Command(BaseCommand):
    help = "Genera un respaldo de PostgreSQL y MongoDB empaquetado y cifrado con GPG."

    # Ejecuta respaldar datos y comunica el resultado al operador.
    def handle(self, *args, **options):
        destino = os.getenv("FYAG_BACKUP_DIR")
        huella = os.getenv("FYAG_BACKUP_GPG_FINGERPRINT", "").strip()
        if not destino or not re.fullmatch(r"[0-9A-Fa-f]{40}|[0-9A-Fa-f]{64}", huella):
            raise CommandError("Configura FYAG_BACKUP_DIR y la huella de la clave pública FYAG_BACKUP_GPG_FINGERPRINT.")
        if connection.vendor != "postgresql" or not settings.MONGO_DB_NAME or not settings.MONGO_URI:
            raise CommandError("El respaldo necesita las conexiones de PostgreSQL y MongoDB.")

        pg_dump, mongodump, gpg = (shutil.which(programa) for programa in ("pg_dump", "mongodump", "gpg"))
        if not all((pg_dump, mongodump, gpg)):
            raise CommandError("Instala pg_dump, mongodump y gpg en el equipo que ejecutará el respaldo.")

        datos_pg = connection.get_connection_params()
        if "-pooler." in datos_pg.get("host", ""):
            raise CommandError("Configura una conexión directa de PostgreSQL para ejecutar pg_dump.")
        entorno_pg = os.environ.copy()
        for campo, variable in (
            ("dbname", "PGDATABASE"), ("user", "PGUSER"), ("password", "PGPASSWORD"),
            ("host", "PGHOST"), ("port", "PGPORT"), ("sslmode", "PGSSLMODE"),
        ):
            if datos_pg.get(campo):
                entorno_pg[variable] = str(datos_pg[campo])

        carpeta = Path(destino).expanduser()
        marca = timezone.now().strftime("%Y%m%dT%H%M%SZ")
        archivo = carpeta / f"fyag-{marca}-{uuid4().hex[:8]}.tar.gpg"
        try:
            carpeta.mkdir(mode=0o700, parents=True, exist_ok=True)
            # Los archivos sin cifrar viven en una carpeta temporal privada y se limpian al salir.
            with TemporaryDirectory(prefix="fyag-respaldo-") as directorio:
                trabajo = Path(directorio)
                sql = trabajo / "postgresql.dump"
                mongo = trabajo / "mongodb.archive.gz"
                config_mongo = trabajo / "mongo.json"
                with os.fdopen(os.open(config_mongo, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as config:
                    json.dump({"uri": settings.MONGO_URI}, config)

                self.ejecutar([pg_dump, "--format=custom", "--no-password", "--file", str(sql)], "PostgreSQL", env=entorno_pg)
                self.ejecutar([
                    mongodump, "--config", str(config_mongo), "--db", settings.MONGO_DB_NAME,
                    "--gzip", f"--archive={mongo}",
                ], "MongoDB")
                if not all(dump.is_file() and dump.stat().st_size for dump in (sql, mongo)):
                    raise CommandError("Una de las bases generó un respaldo vacío.")

                paquete = trabajo / "respaldo.tar"
                with tarfile.open(paquete, "w") as tar:
                    for dump in (sql, mongo):
                        tar.add(dump, arcname=dump.name)

                # Publica el respaldo solo cuando finaliza el cifrado dentro del volumen de destino.
                with TemporaryDirectory(prefix=".fyag-", dir=carpeta) as publicacion:
                    cifrado = Path(publicacion) / "respaldo.gpg"
                    self.ejecutar([
                        gpg, "--batch", "--trust-model", "always", "--recipient", huella,
                        "--output", str(cifrado), "--encrypt", str(paquete),
                    ], "cifrado GPG")
                    if not cifrado.is_file() or not cifrado.stat().st_size:
                        raise CommandError("GPG no generó un archivo cifrado.")
                    os.replace(cifrado, archivo)
        except OSError as error:
            raise CommandError("No se pudo preparar o publicar el archivo de respaldo.") from error
        self.stdout.write(self.style.SUCCESS(f"Respaldo cifrado generado: {archivo}"))

    # Ejecuta la herramienta externa de respaldo con tiempo limite y sin imprimir sus secretos.
    @staticmethod
    def ejecutar(comando, etapa, **kwargs):
        try:
            subprocess.run(
                comando, check=True, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3600, **kwargs,
            )
        except (subprocess.SubprocessError, OSError):
            raise CommandError(f"Falló el respaldo durante la etapa de {etapa}.") from None
