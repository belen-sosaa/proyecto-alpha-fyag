import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from decimal import Decimal
from io import BytesIO
from threading import Barrier
from unittest.mock import patch

from bson import json_util
from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import IntegrityError, connections
from django.test import Client, TestCase, TransactionTestCase, skipUnlessDBFeature
from django.utils import timezone
from django.urls import reverse
from pymongo.errors import ServerSelectionTimeoutError
from pypdf import PdfReader

from apps.bodega.models import Articulo, BitacoraAuditoria, Categoria, EnvioCardex, MovimientoCardex, Obra
from apps.compras.models import EntidadComercial
from apps.bodega.respaldo import procesar_envios_cardex
from apps.empleados.roles import ADMIN_BODEGA, BODEGUERO, FINANZAS, SUPERVISOR, TECNICO
from .models import Despacho, DetalleDespacho, RecepcionDespacho


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class DespachoTransaccionalTests(TestCase):
    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    @classmethod
    def setUpTestData(cls):
        cls.usuario = get_user_model().objects.create_user(username="bodega")
        cls.usuario.groups.add(Group.objects.create(name=BODEGUERO))
        cls.receptor = get_user_model().objects.create_user(username="receptor", first_name="Receptor")
        cls.receptor.groups.add(Group.objects.create(name=SUPERVISOR))
        cls.obra = Obra.objects.create(
            nombre="Obra de prueba", numero_presupuesto="P-001",
            presupuesto_asignado=2000, tecnico_responsable="Técnico original",
        )
        categoria = Categoria.objects.create(nombre="Refrigeración")
        cls.articulo = Articulo.objects.create(
            sku="REF-001", descripcion="Filtro", categoria=categoria, stock_fisico=10, precio_lista=125,
        )

    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    def setUp(self):
        self.client.force_login(self.usuario)

    # Envia los datos del despacho de prueba para verificar preparacion y confirmacion.
    def despachar(self, cantidad):
        return self.client.post(reverse("procesar_despacho"), {
            "articulos": [self.articulo.pk], "obra": self.obra.pk,
            "cantidades": [cantidad], "receptor_asignado": self.receptor.pk,
        })

    # Verifica el escenario: preparar despacho no descontar stock hasta la firma.
    def test_preparar_despacho_no_descontar_stock_hasta_la_firma(self):
        respuesta = self.despachar(3)

        self.assertRedirects(respuesta, reverse("despachos"))
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 10)
        despacho = Despacho.objects.get()
        self.assertEqual(despacho.estado, Despacho.Estado.PENDIENTE_FIRMA)
        self.assertEqual(despacho.receptor_asignado, self.receptor)
        self.assertEqual(despacho.tipo_movimiento, "DESPACHO")
        detalle = despacho.detalles.get()
        self.assertEqual((detalle.articulo_id, detalle.cantidad), (self.articulo.pk, 3))
        self.assertEqual(detalle.subtotal, Decimal("375.00"))
        self.assertEqual(self.obra.costo_materiales, Decimal("0.00"))
        self.assertFalse(MovimientoCardex.objects.exists())
        self.assertFalse(EnvioCardex.objects.exists())
        self.assertTrue(BitacoraAuditoria.objects.filter(entidad="Despacho", id_registro=despacho.pk).exists())

        pagina = self.client.get(reverse("despachos"))
        self.assertTemplateUsed(pagina, "despachos/despacho.html")
        self.assertContains(pagina, f"Despacho #{despacho.pk}")
        self.assertContains(pagina, "REF-001 · Filtro")
        self.assertContains(pagina, "Obra de prueba")
        self.assertContains(pagina, "3 unidad")

    # Verifica el escenario: preparar despacho multi item sin efectos contables.
    def test_preparar_despacho_multi_item_sin_efectos_contables(self):
        segundo = Articulo.objects.create(
            sku="REF-002", descripcion="Válvula", categoria=self.articulo.categoria,
            stock_fisico=6, precio_lista=50,
        )
        respuesta = self.client.post(reverse("procesar_despacho"), {
            "obra": self.obra.pk,
            "receptor_asignado": self.receptor.pk,
            "articulos": [self.articulo.pk, segundo.pk],
            "cantidades": [2, 4],
        })

        self.assertRedirects(respuesta, reverse("despachos"))
        despacho = Despacho.objects.get()
        self.assertEqual(despacho.estado, Despacho.Estado.PENDIENTE_FIRMA)
        self.assertEqual(despacho.detalles.count(), 2)
        self.articulo.refresh_from_db()
        segundo.refresh_from_db()
        self.obra.refresh_from_db()
        self.assertEqual((self.articulo.stock_fisico, segundo.stock_fisico), (10, 6))
        self.assertEqual(self.obra.costo_materiales, Decimal("0.00"))
        self.assertFalse(MovimientoCardex.objects.exists())

    # Verifica el escenario: preparar rechaza receptor inactivo o sin rol.
    def test_preparar_rechaza_receptor_inactivo_o_sin_rol(self):
        sin_rol = get_user_model().objects.create_user(username="sin-rol")
        inactivo = get_user_model().objects.create_user(username="inactivo", is_active=False)
        inactivo.groups.add(Group.objects.get(name=SUPERVISOR))
        for receptor in (sin_rol, inactivo):
            with self.subTest(receptor=receptor):
                respuesta = self.client.post(reverse("procesar_despacho"), {
                    "articulos": [self.articulo.pk],
                    "obra": self.obra.pk,
                    "cantidades": [1],
                    "receptor_asignado": receptor.pk,
                })
                self.assertRedirects(respuesta, reverse("despachos"))
        self.assertFalse(Despacho.objects.exists())

    # Verifica el escenario: anulacion solo aplica a pendientes y no modifica stock.
    def test_anulacion_solo_aplica_a_pendientes_y_no_modifica_stock(self):
        self.despachar(2)
        despacho = Despacho.objects.get()
        respuesta = self.client.post(reverse("anular_despacho", args=[despacho.pk]), {
            "motivo": "Solicitud cancelada por la obra",
        })

        self.assertRedirects(respuesta, reverse("despachos"))
        despacho.refresh_from_db()
        self.articulo.refresh_from_db()
        self.assertEqual(despacho.estado, Despacho.Estado.ANULADO)
        self.assertEqual(self.articulo.stock_fisico, 10)
        self.assertFalse(MovimientoCardex.objects.exists())
        self.assertTrue(BitacoraAuditoria.objects.filter(
            entidad="Despacho", id_registro=despacho.pk, accion="ANULAR",
        ).exists())
        self.assertTrue(self.obra.puede_finalizar())

    # Verifica el escenario: formulario impide finalizar obra con despacho pendiente.
    def test_formulario_impide_finalizar_obra_con_despacho_pendiente(self):
        self.despachar(1)
        admin = get_user_model().objects.create_user(username="admin-obras")
        admin.groups.add(Group.objects.create(name=ADMIN_BODEGA))
        cliente = EntidadComercial.objects.create(
            rut="33333333-3", razon_social="Cliente obra", tipo_entidad="CLIENTE",
        )
        self.client.force_login(admin)

        respuesta = self.client.post(reverse("obra_editar", args=[self.obra.pk]), {
            "nombre": self.obra.nombre,
            "cliente": cliente.pk,
            "numero_presupuesto": "P-001",
            "presupuesto_asignado": "2000",
            "fecha_creacion": timezone.localdate().isoformat(),
            "tipo_servicio": "",
            "estado": Obra.EstadoObra.FINALIZADA,
            "tecnico_responsable": "Técnico original",
            "supervisor_responsable": "",
        })

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "pendiente(s) de firmar o anular")
        self.obra.refresh_from_db()
        self.assertEqual(self.obra.estado, Obra.EstadoObra.ACTIVA)
        self.assertFalse(self.obra.puede_finalizar())

    # Verifica el escenario: despacho no consume stock comprometido.
    def test_despacho_no_consume_stock_comprometido(self):
        Articulo.objects.filter(pk=self.articulo.pk).update(stock_comprometido=4)
        respuesta = self.despachar(7)
        self.assertRedirects(respuesta, reverse("despachos"))
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 10)
        self.assertEqual(self.articulo.stock_disponible, 6)
        self.assertFalse(Despacho.objects.exists())
        self.assertFalse(MovimientoCardex.objects.exists())

    # Verifica el escenario: historial conserva presupuesto tecnico y precio al editar sus fichas.
    def test_historial_conserva_presupuesto_tecnico_y_precio_al_editar_sus_fichas(self):
        self.assertRedirects(self.despachar(3), reverse("despachos"))
        despacho = Despacho.objects.get()
        comprobante = reverse("comprobante_despacho", args=[despacho.pk])
        self.assertNotContains(self.client.get(comprobante), "Precio unitario aplicado")
        editar_articulo = reverse("catalogo_editar", args=[self.articulo.pk])
        self.assertEqual(self.client.post(editar_articulo, {"precio_lista": 500}).status_code, 403)

        admin = get_user_model().objects.create_user(username="bodega_edicion")
        admin.groups.add(Group.objects.create(name=ADMIN_BODEGA))
        self.client.force_login(admin)
        cliente = EntidadComercial.objects.create(rut="11111111-1", razon_social="Cliente", tipo_entidad="CLIENTE")
        self.assertRedirects(self.client.post(reverse("obra_editar", args=[self.obra.pk]), {
            "nombre": self.obra.nombre, "cliente": cliente.pk, "numero_presupuesto": "P-002",
            "presupuesto_asignado": "4000", "tecnico_responsable": "Técnico nuevo",
        }), reverse("obras"))
        proveedor = EntidadComercial.objects.create(rut="22222222-2", razon_social="Proveedor de prueba")
        factura = self.client.post(reverse("registrar_factura"), {
            "proveedor_id": proveedor.pk, "folio": "PRECIO-QA", "fecha_emision": "2026-11-26",
            "detalles": [{
                "articulo_id": self.articulo.pk, "cantidad": 1,
                "precio_unitario_neto": "100", "precio_lista": "500",
            }],
        }, content_type="application/json")
        self.assertEqual(factura.status_code, 201)
        confirmacion = self.client.post(
            reverse("confirmar_ingreso"), {"factura_id": factura.json()["id"]}, content_type="application/json",
        )
        self.assertEqual(confirmacion.status_code, 201)
        self.assertRedirects(self.despachar(1), reverse("despachos"))

        finanzas = get_user_model().objects.create_user(username="finanzas_consulta")
        finanzas.groups.add(Group.objects.create(name=FINANZAS))
        self.client.force_login(finanzas)
        despacho_nuevo = Despacho.objects.latest("pk")
        self.assertContains(
            self.client.get(reverse("comprobante_despacho", args=[despacho_nuevo.pk])), "P-002",
        )
        pagina = self.client.get(comprobante)
        self.assertContains(pagina, "P-001")
        self.assertContains(pagina, "Técnico original")
        self.assertNotContains(pagina, "Técnico nuevo")
        self.assertContains(pagina, "Precio unitario aplicado")
        self.assertNotContains(pagina, reverse("procesar_despacho"))
        despacho.refresh_from_db()
        self.assertEqual(despacho.presupuesto_aplicado, Decimal("2000"))
        self.assertEqual(despacho.precio_unitario_aplicado, Decimal("125"))
        self.assertEqual(despacho.valor_aplicado, Decimal("375"))
        self.assertEqual(despacho_nuevo.precio_unitario_aplicado, Decimal("500"))

    # Verifica el escenario: faltan datos de la obra o precio y no se registra el despacho.
    def test_faltan_datos_de_la_obra_o_precio_y_no_se_registra_el_despacho(self):
        Obra.objects.filter(pk=self.obra.pk).update(tecnico_responsable="")
        self.assertRedirects(self.despachar(3), reverse("despachos"))
        self.comprobar_reversion()

        Obra.objects.filter(pk=self.obra.pk).update(tecnico_responsable="Técnico QA")
        Articulo.objects.filter(pk=self.articulo.pk).update(precio_lista=None)
        self.assertRedirects(self.despachar(3), reverse("despachos"))
        self.comprobar_reversion()

    # Verifica el escenario: lista solo muestra despachos autorizados.
    def test_lista_solo_muestra_despachos_autorizados(self):
        campos = {"articulo": self.articulo, "obra": self.obra, "cantidad": 1}
        propio = Despacho.objects.create(usuario=self.usuario, **campos)
        admin = get_user_model().objects.create_user(username="admin-bodega")
        admin.groups.add(Group.objects.create(name=ADMIN_BODEGA))
        ajeno = Despacho.objects.create(usuario=admin, **campos)
        Despacho.objects.create(usuario=admin, tipo_movimiento="MERMA", **campos)

        pagina = self.client.get(reverse("despachos"))
        self.assertEqual(list(pagina.context["despachos_recientes"]), [propio])

        self.client.force_login(admin)
        pagina = self.client.get(reverse("despachos"))
        self.assertEqual(list(pagina.context["despachos_recientes"]), [ajeno, propio])

        supervisor = get_user_model().objects.create_user(username="supervisor")
        supervisor.groups.add(Group.objects.get(name=SUPERVISOR))
        self.client.force_login(supervisor)
        pagina = self.client.get(reverse("despachos"))
        self.assertNotContains(pagina, "Despachos recientes")

    # Verifica el escenario: bodega y url anterior llevan a despachos.
    def test_bodega_y_url_anterior_llevan_a_despachos(self):
        pagina = self.client.get(reverse("bodega_web"))
        self.assertContains(pagina, f'href="{reverse("despachos")}"')
        self.assertRedirects(self.client.get(reverse("bodega_mobile")), reverse("despachos"))

    # Verifica el escenario: stock insuficiente no genera cambios.
    def test_stock_insuficiente_no_genera_cambios(self):
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            respuesta = self.despachar(11)

        self.assertRedirects(respuesta, reverse("despachos"))
        self.assertEqual(callbacks, [])
        self.comprobar_reversion()

    # Verifica el escenario: bloquea despachos a obras cerradas y conserva su historial.
    def test_bloquea_despachos_a_obras_cerradas_y_conserva_su_historial(self):
        for estado in (
            Obra.EstadoObra.SUSPENDIDA,
            Obra.EstadoObra.CANCELADA,
            Obra.EstadoObra.FINALIZADA,
        ):
            with self.subTest(estado=estado):
                Obra.objects.filter(pk=self.obra.pk).update(estado=estado)
                respuesta = self.despachar(1)

                self.assertRedirects(respuesta, reverse("despachos"))
                self.assertFalse(Despacho.objects.exists())
                self.assertFalse(MovimientoCardex.objects.exists())
                self.articulo.refresh_from_db()
                self.assertEqual(self.articulo.stock_fisico, 10)

    # Verifica el escenario: busqueda de obras solo ofrece estados operativos.
    def test_busqueda_de_obras_solo_ofrece_estados_operativos(self):
        activas = [
            Obra.objects.create(nombre=f"Edificio {estado}", estado=estado)
            for estado in (
                Obra.EstadoObra.ACTIVA,
                Obra.EstadoObra.EN_PROCESO,
            )
        ]
        for estado in (
            Obra.EstadoObra.SUSPENDIDA,
            Obra.EstadoObra.CANCELADA,
            Obra.EstadoObra.FINALIZADA,
        ):
            Obra.objects.create(nombre=f"Edificio {estado}", estado=estado)

        respuesta = self.client.get(reverse("obras_buscar"), {"q": "Edificio"})
        self.assertEqual(
            {obra["id"] for obra in respuesta.json()},
            {obra.pk for obra in activas},
        )

    # Verifica el escenario: articulo inactivo no se puede despachar.
    def test_articulo_inactivo_no_se_puede_despachar(self):
        Articulo.objects.filter(pk=self.articulo.pk).update(activo=False)

        respuesta = self.despachar(1)

        self.assertRedirects(respuesta, reverse("despachos"))
        self.comprobar_reversion()

    # Verifica el escenario: si falla bitacora se revierte el despacho.
    def test_si_falla_bitacora_se_revierte_el_despacho(self):
        with (
            patch("apps.despachos.views.BitacoraAuditoria.objects.create", side_effect=IntegrityError),
            self.assertLogs("apps.despachos.views", level="ERROR"),
            self.captureOnCommitCallbacks(execute=True) as callbacks,
        ):
            respuesta = self.despachar(3)

        self.assertRedirects(respuesta, reverse("despachos"))
        self.assertEqual(callbacks, [])
        self.comprobar_reversion()

    # Verifica el escenario: si falla el respaldo el despacho permanece confirmado.
    def test_si_falla_el_respaldo_el_despacho_permanece_confirmado(self):
        self.despachar(3)
        despacho = Despacho.objects.get()
        self.client.force_login(self.receptor)
        with (
            patch("apps.bodega.respaldo.obtener_base", side_effect=ServerSelectionTimeoutError),
            self.assertLogs("apps.bodega.respaldo", level="ERROR") as logs,
        ):
            respuesta = self.client.post(reverse("registrar_recepcion", args=[despacho.pk]), {
                "firma": json.dumps(RecepcionDespachoTests.firma),
            })

            self.assertEqual(procesar_envios_cardex(1), (0, 1))
        self.assertEqual(EnvioCardex.objects.get().intentos, 1)
        self.assertRedirects(respuesta, reverse("comprobante_despacho", args=[despacho.pk]))
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 7)
        self.assertEqual(Despacho.objects.count(), 1)
        self.assertEqual(MovimientoCardex.objects.count(), 1)
        self.assertTrue(BitacoraAuditoria.objects.filter(entidad="Despacho", id_registro=despacho.pk).exists())
        self.assertIn("Falló el respaldo de Cardex en MongoDB", logs.output[0])
        with patch("apps.bodega.respaldo.obtener_base") as mongo:
            self.assertEqual(procesar_envios_cardex(1), (0, 0))
            mongo.assert_not_called()
            EnvioCardex.objects.update(proximo_intento=timezone.now())
            self.assertEqual(procesar_envios_cardex(1), (1, 0))
            self.assertEqual(procesar_envios_cardex(1), (0, 0))
            escritura = mongo.return_value["cardex"].bulk_write
            escritura.assert_called_once()
        self.assertFalse(EnvioCardex.objects.exists())

    # Verifica que el fallo no deje stock, movimientos ni registros parciales confirmados.
    def comprobar_reversion(self):
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 10)
        self.assertFalse(Despacho.objects.exists())
        self.assertFalse(MovimientoCardex.objects.exists())
        self.assertFalse(BitacoraAuditoria.objects.exists())


class DespachoConcurrenteTests(TransactionTestCase):
    # Django necesita truncado en cascada en la BD temporal por las tablas históricas sin modelo.
    available_apps = [app.name for app in apps.get_app_configs()]

    # Verifica el escenario: dos despachos no consumen la ultima unidad.
    @skipUnlessDBFeature("has_select_for_update")
    def test_dos_despachos_no_consumen_la_ultima_unidad(self):
        grupo = Group.objects.create(name=BODEGUERO)
        clientes = []
        for indice in range(2):
            usuario = get_user_model().objects.create_user(username=f"bodega-concurrente-{indice}")
            usuario.groups.add(grupo)
            cliente = Client()
            cliente.force_login(usuario)
            clientes.append(cliente)
        categoria = Categoria.objects.create(nombre="Refrigeración")
        articulo = Articulo.objects.create(
            sku="REF-CONCURRENTE", descripcion="Filtro", categoria=categoria, stock_fisico=1, precio_lista=125,
        )
        obras = [
            Obra.objects.create(nombre=f"Obra concurrente {indice}")
            for indice in range(2)
        ]
        inicio = Barrier(2, timeout=15)

        # Envia los datos del despacho de prueba para verificar preparacion y confirmacion.
        def despachar(cliente, obra):
            try:
                inicio.wait()
                return cliente.post(reverse("procesar_despacho"), {
                    "articulo": articulo.pk, "obra": obra.pk, "cantidad": 1,
                }).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as ejecutor:
            respuestas = [ejecutor.submit(despachar, cliente, obra) for cliente, obra in zip(clientes, obras)]
            self.assertEqual([respuesta.result(timeout=30) for respuesta in respuestas], [302, 302])
        articulo.refresh_from_db()
        self.assertEqual(articulo.stock_fisico, 0)
        self.assertEqual(Despacho.objects.filter(articulo=articulo).count(), 2)
        self.assertFalse(MovimientoCardex.objects.filter(articulo=articulo).exists())
        self.assertFalse(EnvioCardex.objects.filter(movimiento__articulo=articulo).exists())


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class RecepcionDespachoTests(TestCase):
    firma = [[[28, 80], [45, 52], [70, 55]], [[95, 100], [180, 100]]]

    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    @classmethod
    def setUpTestData(cls):
        usuario = get_user_model()
        grupo_supervisor = Group.objects.create(name=SUPERVISOR)
        cls.supervisor = usuario.objects.create_user(username="supervision", first_name="Ana")
        cls.supervisor.groups.add(grupo_supervisor)
        cls.tecnico = usuario.objects.create_user(username="tecnico")
        cls.tecnico.groups.add(Group.objects.create(name=TECNICO))
        cls.otro_supervisor = usuario.objects.create_user(username="otra-supervision")
        cls.otro_supervisor.groups.add(grupo_supervisor)
        cls.bodeguero = usuario.objects.create_user(username="bodeguero")
        cls.bodeguero.groups.add(Group.objects.create(name=BODEGUERO))
        cls.otro_bodeguero = usuario.objects.create_user(username="otro-bodeguero")
        cls.otro_bodeguero.groups.add(Group.objects.get(name=BODEGUERO))
        cls.admin = usuario.objects.create_user(username="admin-bodega")
        cls.admin.groups.add(Group.objects.create(name=ADMIN_BODEGA))
        categoria = Categoria.objects.create(nombre="Insumos")
        cls.articulo = Articulo.objects.create(
            sku="REF-002", descripcion="Válvula", categoria=categoria, stock_fisico=10,
        )
        obra = Obra.objects.create(nombre="Obra Norte")
        cls.despacho = Despacho.objects.create(
            articulo=cls.articulo, obra=obra, usuario=cls.bodeguero, cantidad=2,
            receptor_asignado=cls.supervisor,
        )
        DetalleDespacho.objects.create(
            despacho=cls.despacho,
            articulo=cls.articulo,
            cantidad=2,
            costo_unitario_aplicado=25,
            subtotal=50,
        )
        cls.comprobante_url = reverse("comprobante_despacho", args=[cls.despacho.pk])
        cls.pdf_url = reverse("descargar_comprobante_despacho", args=[cls.despacho.pk])
        cls.recepcion_url = reverse("registrar_recepcion", args=[cls.despacho.pk])

    # Verifica el escenario: firma confirma y registra stock cardex y bitacora.
    def test_firma_confirma_y_registra_stock_cardex_y_bitacora(self):
        self.client.force_login(self.supervisor)
        self.assertContains(self.client.get(reverse("despachos")), "Revisar y firmar")
        self.assertContains(self.client.get(self.comprobante_url), "<canvas")

        respuesta = self.client.post(self.recepcion_url, {
            "firma": json.dumps(self.firma), "receptor_id": self.otro_supervisor.pk,
        })

        self.assertRedirects(respuesta, self.comprobante_url)
        recepcion = RecepcionDespacho.objects.get(despacho=self.despacho)
        self.assertEqual(recepcion.receptor, self.supervisor)
        self.assertEqual(recepcion.nombre_receptor, "Ana")
        self.assertEqual(recepcion.firma, self.firma)
        self.assertIsNotNone(recepcion.fecha_recepcion)
        self.despacho.refresh_from_db()
        self.assertEqual(self.despacho.estado, Despacho.Estado.CONFIRMADO)
        evento = BitacoraAuditoria.objects.get(entidad="RecepcionDespacho", id_registro=recepcion.pk)
        self.assertEqual(evento.valor_nuevo, {
            "despacho_id": self.despacho.pk, "receptor_id": self.supervisor.pk,
        })
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 8)
        movimiento = MovimientoCardex.objects.get(despacho=self.despacho)
        self.assertEqual(movimiento.cantidad, 2)
        self.assertEqual(movimiento.stock_resultante, 8)
        self.assertEqual(self.despacho.obra.costo_materiales, Decimal("50.00"))
        self.assertTrue(self.despacho.obra.puede_finalizar())

        for usuario in (self.supervisor, self.bodeguero, self.admin):
            with self.subTest(usuario=usuario):
                self.client.force_login(usuario)
                pagina = self.client.get(self.comprobante_url)
                self.assertTemplateUsed(pagina, "despachos/despacho.html")
                self.assertContains(pagina, "Ana")
                self.assertContains(pagina, 'points="28,80 45,52 70,55"')
                self.assertNotContains(pagina, "<canvas")

        for usuario in (self.otro_supervisor, self.otro_bodeguero):
            with self.subTest(usuario=usuario):
                self.client.force_login(usuario)
                self.assertEqual(self.client.get(self.comprobante_url).status_code, 404)

    # Verifica el escenario: validacion y permisos de firma.
    def test_validacion_y_permisos_de_firma(self):
        self.client.force_login(self.bodeguero)
        self.assertEqual(self.client.post(self.recepcion_url, {"firma": json.dumps(self.firma)}).status_code, 403)
        self.client.force_login(self.supervisor)
        self.assertEqual(self.client.get(self.recepcion_url).status_code, 405)

        for firma in ("", "[]", "[[[0,0],[0,0]]]", "[[[0,0],[601,100]]]", "[[[false,0],[12,10]]]", "[[[0,0]],null]"):
            with self.subTest(firma=firma):
                respuesta = self.client.post(self.recepcion_url, {"firma": firma})
                self.assertRedirects(respuesta, self.comprobante_url)
                self.assertFalse(RecepcionDespacho.objects.exists())
        self.assertFalse(BitacoraAuditoria.objects.exists())

    # Verifica el escenario: tecnico activo tambien puede firmar como receptor asignado.
    def test_tecnico_activo_tambien_puede_firmar_como_receptor_asignado(self):
        self.despacho.receptor_asignado = self.tecnico
        self.despacho.save(update_fields=["receptor_asignado"])
        self.client.force_login(self.tecnico)

        self.assertContains(self.client.get(self.comprobante_url), "<canvas")
        respuesta = self.client.post(
            self.recepcion_url,
            {"firma": json.dumps(self.firma)},
        )

        self.assertRedirects(respuesta, self.comprobante_url)
        self.assertEqual(RecepcionDespacho.objects.get().receptor, self.tecnico)

    # Verifica el escenario: pdf descargable con firma y permisos del comprobante.
    def test_pdf_descargable_con_firma_y_permisos_del_comprobante(self):
        self.assertRedirects(self.client.get(self.pdf_url), f"{reverse('login')}?next={self.pdf_url}")
        self.client.force_login(self.supervisor)
        self.assertNotContains(self.client.get(self.comprobante_url), self.pdf_url)
        self.assertEqual(self.client.get(self.pdf_url).status_code, 403)
        self.client.post(self.recepcion_url, {"firma": json.dumps(self.firma)})

        for usuario in (self.supervisor, self.bodeguero, self.admin):
            with self.subTest(usuario=usuario):
                self.client.force_login(usuario)
                self.assertContains(self.client.get(self.comprobante_url), self.pdf_url)
                with closing(self.client.get(self.pdf_url)) as respuesta:
                    self.assertEqual(respuesta.status_code, 200)
                    self.assertEqual(respuesta["Content-Type"], "application/pdf")
                    self.assertIn(f'attachment; filename="despacho-{self.despacho.pk}-firmado.pdf"',
                                  respuesta["Content-Disposition"])
                    self.assertIn("no-store", respuesta["Cache-Control"])
                    pdf = PdfReader(BytesIO(b"".join(respuesta.streaming_content)))
                self.assertEqual(len(pdf.pages), 1)
                pagina = pdf.pages[0]
                texto = pagina.extract_text()
                for dato in ("Obra Norte", "REF-002", "Válvula", "2 unidad", "bodeguero", "Ana", "Firma de recepción"):
                    self.assertIn(dato, texto)
                self.assertTrue(any(
                    operador == b"l" and tuple(punto) == (29.25, 109.2)
                    for punto, operador in pagina.get_contents().operations
                ))

        for usuario in (self.otro_supervisor, self.otro_bodeguero):
            with self.subTest(usuario=usuario):
                self.client.force_login(usuario)
                self.assertEqual(self.client.get(self.pdf_url).status_code, 404)

    # Verifica el escenario: segundo envio no reemplaza la firma.
    def test_segundo_envio_no_reemplaza_la_firma(self):
        self.client.force_login(self.supervisor)
        self.client.post(self.recepcion_url, {"firma": json.dumps(self.firma)})

        self.client.force_login(self.otro_supervisor)
        respuesta = self.client.post(self.recepcion_url, {"firma": "[[[0,0],[40,20]]]"})

        self.assertEqual(respuesta.status_code, 403)
        recepcion = RecepcionDespacho.objects.get()
        self.assertEqual(recepcion.receptor, self.supervisor)
        self.assertEqual(recepcion.firma, self.firma)
        self.assertEqual(BitacoraAuditoria.objects.filter(entidad="RecepcionDespacho").count(), 1)

    # Verifica el escenario: despacho competidor falla al confirmar y no permite doble confirmacion.
    def test_despacho_competidor_falla_al_confirmar_y_no_permite_doble_confirmacion(self):
        segundo = Despacho.objects.create(
            articulo=self.articulo,
            obra=self.despacho.obra,
            usuario=self.bodeguero,
            receptor_asignado=self.supervisor,
            cantidad=9,
        )
        DetalleDespacho.objects.create(
            despacho=segundo,
            articulo=self.articulo,
            cantidad=9,
            costo_unitario_aplicado=25,
            subtotal=225,
        )
        self.client.force_login(self.supervisor)
        primero = self.client.post(self.recepcion_url, {"firma": json.dumps(self.firma)})
        self.assertRedirects(primero, self.comprobante_url)
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 8)

        respuesta_segundo = self.client.post(
            reverse("registrar_recepcion", args=[segundo.pk]),
            {"firma": json.dumps(self.firma)},
        )
        self.assertRedirects(
            respuesta_segundo,
            reverse("comprobante_despacho", args=[segundo.pk]),
        )
        segundo.refresh_from_db()
        self.assertEqual(segundo.estado, Despacho.Estado.PENDIENTE_FIRMA)
        self.assertFalse(RecepcionDespacho.objects.filter(despacho=segundo).exists())

        doble = self.client.post(self.recepcion_url, {"firma": json.dumps(self.firma)})
        self.assertEqual(doble.status_code, 403)
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 8)
        self.assertEqual(MovimientoCardex.objects.filter(despacho=self.despacho).count(), 1)

    # Verifica el escenario: pdf bloqueado en despacho anulado.
    def test_pdf_bloqueado_en_despacho_anulado(self):
        self.despacho.estado = Despacho.Estado.ANULADO
        self.despacho.save(update_fields=["estado"])
        self.client.force_login(self.bodeguero)
        respuesta = self.client.get(self.pdf_url)
        self.assertEqual(respuesta.status_code, 403)
        self.assertNotContains(
            self.client.get(self.comprobante_url),
            self.pdf_url,
        )

    # Verifica el escenario: fallo de auditoria revierte la recepcion.
    def test_fallo_de_auditoria_revierte_la_recepcion(self):
        self.client.force_login(self.supervisor)
        with (
            patch("apps.despachos.views.BitacoraAuditoria.objects.create", side_effect=IntegrityError),
            self.assertLogs("apps.despachos.views", level="ERROR"),
        ):
            respuesta = self.client.post(self.recepcion_url, {"firma": json.dumps(self.firma)})

        self.assertRedirects(respuesta, self.comprobante_url)
        self.assertFalse(RecepcionDespacho.objects.exists())
        self.despacho.refresh_from_db()
        self.assertEqual(self.despacho.estado, Despacho.Estado.PENDIENTE_FIRMA)
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 10)


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class ArticuloPorCodigoTests(TestCase):
    # Se prueba el contrato JSON y los permisos de la consulta que usa el lector.
    @classmethod
    def setUpTestData(cls):
        usuarios = get_user_model()
        cls.bodeguero = usuarios.objects.create_user(username="cuenta_bodega")
        cls.bodeguero.groups.add(Group.objects.create(name=BODEGUERO))
        cls.supervisor = usuarios.objects.create_user(username="cuenta_supervisor")
        cls.supervisor.groups.add(Group.objects.create(name=SUPERVISOR))
        cls.articulo = Articulo.objects.create(
            sku="ENS-002",
            codigo_barras="0012345678905",
            descripcion="Insumo identificado",
            categoria=Categoria.objects.create(nombre="Herramientas"),
        )

    # Verifica el escenario: busqueda exacta conserva los ceros del codigo.
    def test_busqueda_exacta_conserva_los_ceros_del_codigo(self):
        self.client.force_login(self.bodeguero)
        url = reverse("articulo_por_codigo")
        resultado = self.client.get(url, {"codigo": " 0012345678905 "})
        self.assertEqual(resultado.status_code, 200)
        self.assertEqual(resultado.json(), {
            "id": self.articulo.pk,
            "sku": "ENS-002",
            "codigo_barras": "0012345678905",
            "descripcion": "Insumo identificado",
            "unidad_medida": "unidad",
        })
        self.assertEqual(self.client.get(url, {"codigo": "12345678905"}).status_code, 404)
        self.assertEqual(self.client.get(url, {"codigo": "  "}).status_code, 400)
        self.assertEqual(self.client.get(url, {"codigo": "1" * 101}).status_code, 400)
        self.assertEqual(self.client.post(url).status_code, 405)

    # Verifica el escenario: busqueda por codigo no devuelve articulos inactivos.
    def test_busqueda_por_codigo_no_devuelve_articulos_inactivos(self):
        self.client.force_login(self.bodeguero)
        Articulo.objects.filter(pk=self.articulo.pk).update(activo=False)

        respuesta = self.client.get(
            reverse("articulo_por_codigo"),
            {"codigo": self.articulo.codigo_barras},
        )

        self.assertEqual(respuesta.status_code, 404)

    # Verifica el escenario: consulta requiere sesion y perm solo de despacho o recepcion.
    def test_consulta_requiere_sesion_y_perm_solo_de_despacho_o_recepcion(self):
        url = reverse("articulo_por_codigo")
        self.assertRedirects(self.client.get(url), f"{reverse('login')}?next={url}")
        self.client.force_login(self.supervisor)
        consulta = self.client.get(url, {"codigo": self.articulo.codigo_barras})
        self.assertEqual(consulta.status_code, 200)
        self.assertEqual(consulta.json()["id"], self.articulo.pk)
        self.assertEqual(self.client.post(reverse("procesar_despacho")).status_code, 403)

    # Verifica el escenario: lector se muestra en nuevo despacho segun el rol.
    def test_lector_se_muestra_en_nuevo_despacho_segun_el_rol(self):
        url = reverse("despachos")
        self.assertEqual(reverse("despachos_web"), url)
        self.client.force_login(self.bodeguero)
        pagina = self.client.get(url)
        self.assertContains(pagina, 'id="lector-codigo"')
        self.assertContains(pagina, f'data-url="{reverse("articulo_por_codigo")}"')
        self.assertContains(pagina, 'id="menu-operativo"')
        self.client.force_login(self.supervisor)
        self.assertNotContains(self.client.get(url), 'id="lector-codigo"')

    # Verifica el escenario: escaneo busca el codigo equivalente solo si es inequivoco.
    def test_escaneo_busca_el_codigo_equivalente_solo_si_es_inequivoco(self):
        self.client.force_login(self.bodeguero)
        url = reverse("articulo_por_codigo")
        consulta = {"codigo": "012345678905", "formato": "UPC_A"}
        respuesta = self.client.get(url, consulta)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.json()["id"], self.articulo.pk)
        self.assertEqual(self.client.get(url, {"codigo": consulta["codigo"]}).status_code, 404)

        Articulo.objects.create(
            sku="ENS-003", codigo_barras=consulta["codigo"],
            descripcion="Otro registro", categoria=self.articulo.categoria,
        )
        self.assertEqual(self.client.get(url, consulta).status_code, 409)
