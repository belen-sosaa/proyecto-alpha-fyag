from unittest.mock import patch

from bson import json_util
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from pymongo.errors import PyMongoError

from apps.bodega.respaldo import procesar_envios_cardex
from apps.empleados.roles import (
    ADMIN_BODEGA,
    AUDITOR,
    BODEGUERO,
    FINANZAS,
    GERENTE,
    SUPERVISOR,
)
from .models import Articulo, BitacoraAuditoria, Categoria, EnvioCardex, MovimientoCardex


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class UsoInternoYAjusteTests(TestCase):
    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.gerente = User.objects.create_user(username="gerente-mov")
        cls.gerente.groups.add(Group.objects.get_or_create(name=GERENTE)[0])

        cls.admin_bodega = User.objects.create_user(username="admin-bodega-mov")
        cls.admin_bodega.groups.add(Group.objects.get_or_create(name=ADMIN_BODEGA)[0])

        cls.bodeguero = User.objects.create_user(username="bodeguero-mov")
        cls.bodeguero.groups.add(Group.objects.get_or_create(name=BODEGUERO)[0])

        cls.finanzas = User.objects.create_user(username="finanzas-mov")
        cls.finanzas.groups.add(Group.objects.get_or_create(name=FINANZAS)[0])

        cls.supervisor = User.objects.create_user(username="supervisor-mov")
        cls.supervisor.groups.add(Group.objects.get_or_create(name=SUPERVISOR)[0])

        cls.auditor = User.objects.create_user(username="auditor-mov")
        cls.auditor.groups.add(Group.objects.get_or_create(name=AUDITOR)[0])

        categoria = Categoria.objects.create(nombre="Refrigeración")
        cls.articulo = Articulo.objects.create(
            sku="UI-AJ-001",
            descripcion="Válvula de expansión",
            categoria=categoria,
            stock_fisico=10,
            stock_comprometido=0,
        )

    # Envia el movimiento por API con el tipo de contenido que espera el servidor.
    def _post_json(self, url_name, payload):
        return self.client.post(
            reverse(url_name),
            payload,
            content_type="application/json",
        )

    # --- USO INTERNO ---

    # Verifica el escenario: uso interno web exito y trazabilidad.
    def test_uso_interno_web_exito_y_trazabilidad(self):
        self.client.force_login(self.bodeguero)
        url = reverse("uso_interno_crear")
        panel_bodega = self.client.get(reverse("bodega_web"))
        self.assertContains(panel_bodega, "Uso interno")
        self.assertContains(
            panel_bodega,
            f'<a class="accion" href="{url}">Registrar uso interno</a>',
        )
        self.assertNotContains(panel_bodega, f'href="{reverse("ajuste_crear")}"')
        pagina = self.client.get(url)
        self.assertEqual(pagina.status_code, 200)
        self.assertContains(pagina, "Registrar uso interno")
        self.assertContains(pagina, reverse("uso_interno_crear"))
        self.assertNotContains(pagina, reverse("ajuste_crear"))
        self.assertEqual(pagina.context["modulo_actual"]["clave"], "bodega")
        self.assertContains(pagina, f'href="{url}" aria-current="page">Uso interno</a>')

        respuesta = self.client.post(url, {
            "articulo_id": self.articulo.pk,
            "cantidad": 3,
            "destino": "  Taller central / Juan Pérez  ",
            "justificacion": "  Mantención de banco de pruebas  ",
        })

        self.assertRedirects(respuesta, reverse("bodega_web"))
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 7)

        mov = MovimientoCardex.objects.get()
        self.assertEqual(mov.tipo, MovimientoCardex.Tipo.USO_INTERNO)
        self.assertEqual(mov.cantidad, 3)
        self.assertEqual(mov.stock_resultante, 7)
        self.assertIn("Taller central / Juan Pérez", mov.justificacion)
        self.assertIn("Mantención de banco de pruebas", mov.justificacion)
        self.assertEqual(mov.documento_referencia, "Taller central / Juan Pérez")
        self.assertEqual(json_util.loads(EnvioCardex.objects.get().documento)["operacion"], "uso_interno")
        self.assertEqual(json_util.loads(EnvioCardex.objects.get().documento)["movimiento_id"], mov.pk)

        evento = BitacoraAuditoria.objects.get(entidad="MovimientoCardex", id_registro=mov.pk)
        self.assertEqual(evento.valor_anterior["stock_fisico"], 10)
        self.assertEqual(evento.valor_nuevo["stock_fisico"], 7)
        self.assertEqual(evento.valor_nuevo["tipo"], MovimientoCardex.Tipo.USO_INTERNO)
        self.assertEqual(evento.valor_nuevo["destino"], "Taller central / Juan Pérez")

    # Verifica el escenario: uso interno stock insuficiente y campos vacios rechazados.
    def test_uso_interno_stock_insuficiente_y_campos_vacios_rechazados(self):
        self.client.force_login(self.bodeguero)
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            for motivo in ("", "   \n\t "):
                resp = self._post_json("registrar_uso_interno", {
                    "articulo_id": self.articulo.pk,
                    "cantidad": 2,
                    "destino": "Taller",
                    "justificacion": motivo,
                })
                self.assertEqual(resp.status_code, 400)

            for destino in ("", "   "):
                resp = self._post_json("registrar_uso_interno", {
                    "articulo_id": self.articulo.pk,
                    "cantidad": 2,
                    "destino": destino,
                    "justificacion": "Consumo interno",
                })
                self.assertEqual(resp.status_code, 400)

            # Respeta stock_comprometido (disponible = 10 - 9 = 1)
            Articulo.objects.filter(pk=self.articulo.pk).update(stock_comprometido=9)
            resp_comp = self._post_json("registrar_uso_interno", {
                "articulo_id": self.articulo.pk,
                "cantidad": 2,
                "destino": "Taller",
                "justificacion": "Prueba stock comprometido",
            })
            self.assertEqual(resp_comp.status_code, 409)
            Articulo.objects.filter(pk=self.articulo.pk).update(stock_comprometido=0)

            resp_exceso = self._post_json("registrar_uso_interno", {
                "articulo_id": self.articulo.pk,
                "cantidad": 11,
                "destino": "Taller",
                "justificacion": "Excede stock",
            })
            self.assertEqual(resp_exceso.status_code, 409)

        self.assertEqual(callbacks, [])
        self.assertFalse(MovimientoCardex.objects.exists())
        self.assertFalse(BitacoraAuditoria.objects.exists())
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 10)

    def test_uso_interno_permisos_por_rol_y_tolerancia_mongo(self):
        # Anónimo
        self.assertEqual(self.client.get(reverse("uso_interno_crear")).status_code, 302)
        self.assertEqual(
            self._post_json("registrar_uso_interno", {
                "articulo_id": self.articulo.pk, "cantidad": 1, "destino": "Taller", "justificacion": "Motivo",
            }).status_code,
            401,
        )

        # Roles sin permiso operativo de bodega
        for usuario in (self.finanzas, self.supervisor, self.auditor):
            self.client.force_login(usuario)
            self.assertEqual(self.client.get(reverse("uso_interno_crear")).status_code, 403)
            self.assertEqual(
                self._post_json("registrar_uso_interno", {
                    "articulo_id": self.articulo.pk, "cantidad": 1, "destino": "Taller", "justificacion": "Motivo",
                }).status_code,
                403,
            )

        # Fallo de MongoDB no revierte PostgreSQL
        self.client.force_login(self.admin_bodega)
        with (
            patch("apps.bodega.respaldo.obtener_base", side_effect=PyMongoError("Mongo no disponible")),
            self.assertLogs("apps.bodega.respaldo", level="ERROR"),
        ):
            resp = self._post_json("registrar_uso_interno", {
                "articulo_id": self.articulo.pk,
                "cantidad": 2,
                "destino": "Oficina Chillán",
                "justificacion": "Reparación interna",
            })
            self.assertEqual(procesar_envios_cardex(1), (0, 1))
        self.assertEqual(EnvioCardex.objects.get().intentos, 1)
        self.assertEqual(resp.status_code, 201)
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 8)
        self.assertEqual(MovimientoCardex.objects.filter(tipo=MovimientoCardex.Tipo.USO_INTERNO).count(), 1)

    # --- AJUSTE ---

    # Verifica el escenario: ajuste incremento y disminucion con auditoria.
    def test_ajuste_incremento_y_disminucion_con_auditoria(self):
        self.client.force_login(self.admin_bodega)
        url = reverse("ajuste_crear")
        panel_bodega = self.client.get(reverse("bodega_web"))
        self.assertContains(panel_bodega, "Ajuste de stock")
        self.assertContains(panel_bodega, f'href="{url}"')
        pagina = self.client.get(url)
        self.assertEqual(pagina.status_code, 200)
        self.assertContains(pagina, "Registrar ajuste de inventario")
        self.assertContains(pagina, reverse("uso_interno_crear"))
        self.assertContains(pagina, reverse("ajuste_crear"))
        self.assertEqual(pagina.context["modulo_actual"]["clave"], "bodega")
        self.assertContains(pagina, f'href="{url}" aria-current="page">Ajuste de stock</a>')

        # Incremento (+4 -> 14)
        with self.captureOnCommitCallbacks(execute=True):
            resp_inc = self.client.post(url, {
                "articulo_id": self.articulo.pk,
                "sentido": "INCREMENTO",
                "cantidad": 4,
                "justificacion": "Hallazgo de unidades en pasillo B",
            })
        self.assertRedirects(resp_inc, reverse("bodega_web"))
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 14)

        mov_inc = MovimientoCardex.objects.get()
        self.assertEqual(mov_inc.tipo, MovimientoCardex.Tipo.AJUSTE)
        self.assertEqual(mov_inc.cantidad, 4)
        self.assertEqual(mov_inc.stock_resultante, 14)
        self.assertIn("[INCREMENTO]", mov_inc.justificacion)
        self.assertIn("Hallazgo de unidades en pasillo B", mov_inc.justificacion)

        ev_inc = BitacoraAuditoria.objects.get(entidad="MovimientoCardex", id_registro=mov_inc.pk)
        self.assertEqual(ev_inc.valor_anterior["stock_fisico"], 10)
        self.assertEqual(ev_inc.valor_nuevo["stock_fisico"], 14)
        self.assertEqual(ev_inc.valor_nuevo["sentido"], "INCREMENTO")
        self.assertEqual(ev_inc.valor_nuevo["variacion_stock"], 4)

        # Disminución como Gerente (-5 -> 9)
        self.client.force_login(self.gerente)
        with self.captureOnCommitCallbacks(execute=True):
            resp_dis = self._post_json("registrar_ajuste", {
                "articulo_id": self.articulo.pk,
                "sentido": "DISMINUCION",
                "cantidad": 5,
                "justificacion": "Corrección por conteo físico semanal",
            })
        self.assertEqual(resp_dis.status_code, 201)
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 9)

        mov_dis = MovimientoCardex.objects.order_by("-pk").first()
        self.assertEqual(mov_dis.tipo, MovimientoCardex.Tipo.AJUSTE)
        self.assertEqual(mov_dis.stock_resultante, 9)
        self.assertIn("[DISMINUCION]", mov_dis.justificacion)

        ev_dis = BitacoraAuditoria.objects.get(entidad="MovimientoCardex", id_registro=mov_dis.pk)
        self.assertEqual(ev_dis.valor_anterior["stock_fisico"], 14)
        self.assertEqual(ev_dis.valor_nuevo["stock_fisico"], 9)
        self.assertEqual(ev_dis.valor_nuevo["variacion_stock"], -5)

    # Verifica el escenario: ajuste validaciones stock y justificacion.
    def test_ajuste_validaciones_stock_y_justificacion(self):
        self.client.force_login(self.gerente)
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            for motivo in ("", "  \t\n  "):
                resp = self._post_json("registrar_ajuste", {
                    "articulo_id": self.articulo.pk,
                    "sentido": "INCREMENTO",
                    "cantidad": 2,
                    "justificacion": motivo,
                })
                self.assertEqual(resp.status_code, 400)

            # Sentido inválido
            resp_sentido = self._post_json("registrar_ajuste", {
                "articulo_id": self.articulo.pk,
                "sentido": "OTRO",
                "cantidad": 2,
                "justificacion": "Motivo válido",
            })
            self.assertEqual(resp_sentido.status_code, 400)

            # Disminución que viola stock_disponible por stock_comprometido
            Articulo.objects.filter(pk=self.articulo.pk).update(stock_comprometido=8)
            resp_comp = self._post_json("registrar_ajuste", {
                "articulo_id": self.articulo.pk,
                "sentido": "DISMINUCION",
                "cantidad": 3,
                "justificacion": "Discrepancia conteo",
            })
            self.assertEqual(resp_comp.status_code, 409)
            Articulo.objects.filter(pk=self.articulo.pk).update(stock_comprometido=0)

            # Disminución mayor al stock físico
            resp_exceso = self._post_json("registrar_ajuste", {
                "articulo_id": self.articulo.pk,
                "sentido": "DISMINUCION",
                "cantidad": 11,
                "justificacion": "Discrepancia conteo",
            })
            self.assertEqual(resp_exceso.status_code, 409)

        self.assertEqual(callbacks, [])
        self.assertFalse(MovimientoCardex.objects.exists())
        self.assertFalse(BitacoraAuditoria.objects.exists())
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 10)

    def test_ajuste_restringido_exclusivamente_a_gerente_y_admin_bodega(self):
        # Anónimo
        self.assertEqual(self.client.get(reverse("ajuste_crear")).status_code, 302)
        self.assertEqual(
            self._post_json("registrar_ajuste", {
                "articulo_id": self.articulo.pk,
                "sentido": "INCREMENTO",
                "cantidad": 1,
                "justificacion": "Corrección",
            }).status_code,
            401,
        )

        # Bodeguero, Finanzas, Supervisor y Auditor deben ser bloqueados (403)
        for usuario in (self.bodeguero, self.finanzas, self.supervisor, self.auditor):
            self.client.force_login(usuario)
            with self.subTest(usuario=usuario.username):
                self.assertEqual(self.client.get(reverse("ajuste_crear")).status_code, 403)
                self.assertEqual(
                    self._post_json("registrar_ajuste", {
                        "articulo_id": self.articulo.pk,
                        "sentido": "INCREMENTO",
                        "cantidad": 1,
                        "justificacion": "Corrección",
                    }).status_code,
                    403,
                )

    # Verifica el escenario: inalterabilidad cardex para uso interno y ajuste.
    def test_inalterabilidad_cardex_para_uso_interno_y_ajuste(self):
        self.client.force_login(self.admin_bodega)
        self.assertEqual(
            self._post_json("registrar_uso_interno", {
                "articulo_id": self.articulo.pk,
                "cantidad": 1,
                "destino": "Bodega 2",
                "justificacion": "Traslado interno",
            }).status_code,
            201,
        )
        self.assertEqual(
            self._post_json("registrar_ajuste", {
                "articulo_id": self.articulo.pk,
                "sentido": "INCREMENTO",
                "cantidad": 2,
                "justificacion": "Corrección inventario",
            }).status_code,
            201,
        )

        for mov in MovimientoCardex.objects.all():
            with self.assertRaises(ValueError):
                mov.save()
            with self.assertRaises(ValueError):
                mov.delete()
            with self.assertRaises(IntegrityError), transaction.atomic():
                MovimientoCardex.objects.filter(pk=mov.pk).update(cantidad=99)
            with self.assertRaises(IntegrityError), transaction.atomic():
                MovimientoCardex.objects.filter(pk=mov.pk).delete()
