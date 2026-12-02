from io import StringIO
from pathlib import Path
from subprocess import CalledProcessError
from tempfile import TemporaryDirectory
from unittest.mock import patch
import os
import tarfile

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
@override_settings(MONGO_URI="mongodb://localhost", MONGO_DB_NAME="fyag_pruebas")
class RespaldosTests(SimpleTestCase):
    # Verifica el escenario: publica solo despues de cifrar ambos dumps.
    @patch("apps.bodega.management.commands.respaldar_datos.shutil.which", side_effect=lambda nombre: nombre)
    @patch("apps.bodega.management.commands.respaldar_datos.subprocess.run")
    @patch("apps.bodega.management.commands.respaldar_datos.connection")
    def test_publica_solo_despues_de_cifrar_ambos_dumps(self, conexion, ejecutar, buscar):
        conexion.vendor = "postgresql"
        conexion.get_connection_params.return_value = {"host": "localhost", "dbname": "pruebas"}

        # Prepara las salidas simuladas de las herramientas de respaldo sin usar bases reales.
        def generar(comando, **kwargs):
            programa = comando[0]
            if programa == "pg_dump":
                Path(comando[-1]).write_bytes(b"dump de prueba")
            elif programa == "mongodump":
                Path(comando[-1].split("=", 1)[1]).write_bytes(b"archivo de prueba")
            else:
                with tarfile.open(comando[-1]) as paquete:
                    self.assertCountEqual(paquete.getnames(), ["postgresql.dump", "mongodb.archive.gz"])
                Path(comando[comando.index("--output") + 1]).write_bytes(b"cifrado simulado")

        ejecutar.side_effect = generar
        with TemporaryDirectory() as carpeta, patch.dict(os.environ, {
            "FYAG_BACKUP_DIR": carpeta, "FYAG_BACKUP_GPG_FINGERPRINT": "1" * 40,
        }):
            call_command("respaldar_datos", stdout=StringIO())
            archivos = list(Path(carpeta).iterdir())
            self.assertEqual(len(archivos), 1)
            self.assertTrue(archivos[0].name.endswith(".tar.gpg"))
            self.assertEqual(archivos[0].read_bytes(), b"cifrado simulado")

            # Simula un fallo de cifrado para verificar que no se publique un respaldo incompleto.
            def fallar_al_cifrar(comando, **kwargs):
                if comando[0] == "gpg":
                    raise CalledProcessError(1, comando)
                generar(comando, **kwargs)

            ejecutar.side_effect = fallar_al_cifrar
            with self.assertRaisesMessage(CommandError, "cifrado GPG"):
                call_command("respaldar_datos", stdout=StringIO())
            self.assertEqual(list(Path(carpeta).iterdir()), archivos)
