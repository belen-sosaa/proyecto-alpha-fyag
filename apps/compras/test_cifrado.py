from importlib import import_module
from types import SimpleNamespace

from cryptography.fernet import Fernet
from django.apps import apps
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db import connection, transaction
from django.test import TestCase, override_settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.urls import reverse

from apps.empleados.roles import ROLES, FINANZAS, GERENTE, ADMIN_TI
from .cifrado import PREFIJO, descifrar
from .models import EntidadComercial


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class CifradoBancarioTests(TestCase):
    # Crea el registro base que necesita el escenario de prueba sin repetir su preparacion.
    def crear(self):
        return EntidadComercial.objects.create(
            rut="11111111-1", razon_social="Proveedor",
            banco="Banco prueba", tipo_cuenta="Corriente", numero_cuenta="000123456",
            correo_pagos="pagos@example.com", datos_bancarios="Cuenta antigua 987654",
        )

    # Lee los campos directamente desde SQL para comprobar que no se almacena texto bancario plano.
    def valores_sql(self, pk):
        with connection.cursor() as cursor:
            cursor.execute("SELECT banco, tipo_cuenta, numero_cuenta, correo_pagos, datos_bancarios FROM bodega_entidadcomercial WHERE id = %s", [pk])
            return cursor.fetchone()

    # Verifica el escenario: cifra en sql y conserva edicion y validacion.
    def test_cifra_en_sql_y_conserva_edicion_y_validacion(self):
        ficha = self.crear()
        anteriores = self.valores_sql(ficha.pk)
        for valor in anteriores:
            self.assertTrue(valor.startswith(PREFIJO))
            self.assertNotIn("000123456", valor)
        ficha.refresh_from_db()
        self.assertEqual(ficha.numero_cuenta, "000123456")
        self.assertEqual(ficha.correo_pagos, "pagos@example.com")
        ficha.save()
        self.assertNotEqual(anteriores, self.valores_sql(ficha.pk))
        EntidadComercial.objects.filter(pk=ficha.pk).update(numero_cuenta="000999")
        ficha.refresh_from_db()
        self.assertEqual(ficha.numero_cuenta, "000999")
        from .entidades import EntidadForm
        self.assertEqual(EntidadForm().fields["numero_cuenta"].max_length, 50)
        with self.assertRaises(ValidationError):
            EntidadForm().fields["correo_pagos"].clean("no-es-correo")

    # Verifica el escenario: sin clave o clave incorrecta no revela datos.
    def test_sin_clave_o_clave_incorrecta_no_revela_datos(self):
        ficha = self.crear()
        for claves in ((), (Fernet.generate_key().decode(),), ("invalida",)):
            with self.subTest(claves=bool(claves)), override_settings(BANK_DATA_KEYS=claves):
                with self.assertRaises(ImproperlyConfigured):
                    ficha.refresh_from_db()
                if not claves or claves == ("invalida",):
                    with self.assertRaises(ImproperlyConfigured), transaction.atomic():
                        EntidadComercial.objects.filter(pk=ficha.pk).update(numero_cuenta="nuevo")

    # Verifica el escenario: manipulacion y texto plano se rechazan.
    def test_manipulacion_y_texto_plano_se_rechazan(self):
        for valor in ("123456", PREFIJO + "invalido"):
            with self.assertRaises(ImproperlyConfigured):
                descifrar(valor)

    # Verifica el escenario: rotacion conserva lectura y escribe con clave nueva.
    def test_rotacion_conserva_lectura_y_escribe_con_clave_nueva(self):
        ficha = self.crear()
        nueva = Fernet.generate_key().decode()
        with override_settings(BANK_DATA_KEYS=(nueva, *settings.BANK_DATA_KEYS)):
            ficha.refresh_from_db()
            ficha.save()
        with override_settings(BANK_DATA_KEYS=(nueva,)):
            ficha.refresh_from_db()
            self.assertEqual(ficha.numero_cuenta, "000123456")

    # Verifica el escenario: migracion protege datos anteriores y respeta vacios.
    def test_migracion_protege_datos_anteriores_y_respeta_vacios(self):
        ficha = EntidadComercial.objects.create(rut="11111111-1", razon_social="Anterior")
        with connection.cursor() as cursor:
            cursor.execute("UPDATE bodega_entidadcomercial SET banco = %s, numero_cuenta = %s, datos_bancarios = NULL WHERE id = %s", ["Banco anterior", "000777", ficha.pk])
        migracion = import_module("apps.compras.migrations.0008_cifrar_datos_bancarios")
        editor = SimpleNamespace(connection=connection, quote_name=connection.ops.quote_name)
        migracion.proteger_existentes(apps, editor)
        ficha.refresh_from_db()
        self.assertEqual(ficha.banco, "Banco anterior")
        self.assertEqual(ficha.numero_cuenta, "000777")
        self.assertEqual(ficha.correo_pagos, "")
        self.assertIsNone(ficha.datos_bancarios)
        self.assertTrue(self.valores_sql(ficha.pk)[2].startswith(PREFIJO))

    # Verifica el escenario: acceso por rol y no cache.
    def test_acceso_por_rol_y_no_cache(self):
        ficha = self.crear()
        for indice, rol in enumerate(ROLES):
            usuario = get_user_model().objects.create_user(username=f"banco{indice}")
            grupo, _ = Group.objects.get_or_create(name=rol)
            usuario.groups.add(grupo)
            self.client.force_login(usuario)
            respuesta = self.client.get(reverse("entidad_editar", args=[ficha.pk]))
            self.assertEqual(respuesta.status_code, 200 if rol in (FINANZAS, GERENTE) else 403)
            if rol in (FINANZAS, GERENTE):
                self.assertIn("no-store", respuesta.headers["Cache-Control"])
            if rol not in (FINANZAS, GERENTE):
                self.assertNotIn(b"000123456", respuesta.content)
        usuario.is_staff = usuario.is_superuser = True
        usuario.groups.set([Group.objects.get(name=ADMIN_TI)])
        usuario.save()
        self.client.force_login(usuario)
        self.assertEqual(self.client.get(reverse("admin:compras_entidadcomercial_change", args=[ficha.pk])).status_code, 403)
