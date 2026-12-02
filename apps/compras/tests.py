from decimal import Decimal
from unittest.mock import patch

from bson import json_util
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import IntegrityError
from django.test import TestCase
from django.urls import reverse

from apps.bodega.models import Articulo, BitacoraAuditoria, Categoria, EnvioCardex, MovimientoCardex
from apps.empleados.roles import ADMIN_BODEGA, BODEGUERO, FINANZAS
from .models import DetalleFactura, EntidadComercial, FacturaCompra


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class IngresoFacturaTests(TestCase):
    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    @classmethod
    def setUpTestData(cls):
        cls.usuarios = {}
        for rol in (ADMIN_BODEGA, BODEGUERO, FINANZAS):
            usuario = get_user_model().objects.create_user(username=rol)
            usuario.groups.add(Group.objects.create(name=rol))
            cls.usuarios[rol] = usuario
        cls.proveedor = EntidadComercial.objects.create(rut="11111111-1", razon_social="Proveedor QA")
        categoria = Categoria.objects.create(nombre="Repuestos")
        cls.articulo = Articulo.objects.create(sku="QA-1", descripcion="Filtro", categoria=categoria, stock_fisico=10)
        cls.otro_articulo = Articulo.objects.create(sku="QA-2", descripcion="Válvula", categoria=categoria, stock_fisico=2)

    # Construye una compra de prueba y la envia al endpoint de registro.
    def registrar(self):
        return self.client.post(reverse("registrar_factura"), {
            "proveedor_id": self.proveedor.pk,
            "folio": "00001",
            "fecha_emision": "2026-11-19",
            "detalles": [
                {"articulo_id": self.articulo.pk, "cantidad": 2, "precio_unitario_neto": "100.00",
                 "descuento_1": "10", "descuento_2": "5", "descuento_3": "2"},
                {"articulo_id": self.otro_articulo.pk, "cantidad": 3, "precio_unitario_neto": "20.00"},
            ],
        }, content_type="application/json")

    # Solicita la recepcion del documento de prueba para comprobar sus efectos sobre inventario.
    def confirmar(self, factura_id):
        return self.client.post(reverse("confirmar_ingreso"), {"factura_id": factura_id},
                                content_type="application/json")

    # Prepara documentos de distintos tipos para verificar referencias y reglas de abastecimiento.
    def registrar_documento(
        self, tipo, folio, lineas, origen=None, proveedor=None, descuentos_generales="0.00",
    ):
        return self.client.post(reverse("registrar_factura"), {
            "proveedor_id": (proveedor or self.proveedor).pk, "folio": folio,
            "tipo_documento": tipo, "fecha_emision": "2026-11-22", "documento_origen_id": origen,
            "descuentos_generales": descuentos_generales,
            "detalles": lineas,
        }, content_type="application/json")

    # Verifica el escenario: factura web con varias lineas y precio de lista al confirmar.
    def test_factura_web_con_varias_lineas_y_precio_de_lista_al_confirmar(self):
        self.client.force_login(self.usuarios[ADMIN_BODEGA])
        vista = reverse("vista_registrar_compra")
        self.assertContains(self.client.get(vista), "detalles-TOTAL_FORMS")
        respuesta = self.client.post(vista, {
            "proveedor_id": self.proveedor.pk, "folio": "WEB-VARIAS", "fecha_emision": "2026-11-22",
            "tipo_documento": "FACTURA", "detalles-TOTAL_FORMS": 2, "detalles-INITIAL_FORMS": 0,
            "detalles-0-articulo_id": self.articulo.pk, "detalles-0-cantidad": 3,
            "detalles-0-precio_unitario_neto": "100.00", "detalles-0-descuento_1": "10",
            "detalles-0-precio_lista": "140.00",
            "detalles-1-articulo_id": self.otro_articulo.pk, "detalles-1-cantidad": 1,
            "detalles-1-precio_unitario_neto": "20.00",
        })
        self.assertRedirects(respuesta, reverse("compras"))
        factura = FacturaCompra.objects.get(folio="WEB-VARIAS")
        self.assertEqual(factura.detalles.count(), 2)
        self.assertEqual(str(factura.total), "345.10")
        self.articulo.refresh_from_db()
        self.assertIsNone(self.articulo.precio_lista)
        self.assertEqual(self.confirmar(factura.pk).status_code, 201)
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 13)
        self.assertEqual(str(self.articulo.precio_lista), "140.00")
        self.otro_articulo.refresh_from_db()
        self.assertIsNone(self.otro_articulo.precio_lista)
        self.assertTrue(BitacoraAuditoria.objects.filter(
            accion="COMPRA", entidad="Articulo", id_registro=self.articulo.pk,
        ).exists())

    # Verifica el escenario: guia y factura asociada actualizan existencias una sola vez.
    def test_guia_y_factura_asociada_actualizan_existencias_una_sola_vez(self):
        self.client.force_login(self.usuarios[ADMIN_BODEGA])
        linea = {"articulo_id": self.articulo.pk, "cantidad": 4}
        registro = self.registrar_documento("GUIA_DESPACHO", "GUIA-1", [linea])
        self.assertEqual(registro.status_code, 201, registro.content)
        guia_id = registro.json()["id"]
        self.assertEqual(registro.json()["iva"], "0.00")
        self.assertEqual(self.confirmar(guia_id).status_code, 201)
        datos_factura = {**linea, "precio_unitario_neto": "100", "precio_lista": "150"}
        distinta = self.registrar_documento("FACTURA", "N-2", [{**datos_factura, "cantidad": 3}], guia_id)
        self.assertEqual(distinta.status_code, 400)
        registro = self.registrar_documento("FACTURA", "N-2", [datos_factura], guia_id)
        self.assertEqual(registro.status_code, 201, registro.content)
        duplicada = self.registrar_documento("FACTURA", "N-3", [datos_factura], guia_id)
        self.assertEqual(duplicada.status_code, 409)
        self.assertEqual(duplicada.json()["codigo"], "GUIA_YA_FACTURADA")
        confirmacion = self.confirmar(registro.json()["id"])
        self.assertEqual(confirmacion.status_code, 201, confirmacion.content)
        self.assertEqual(confirmacion.json()["movimientos"], [])
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 14)
        self.assertEqual(str(self.articulo.precio_lista), "150.00")
        self.assertEqual(MovimientoCardex.objects.get().documento_referencia, "Guía de despacho GUIA-1")

    # Verifica el escenario: factura asociada revaloriza solo las unidades de su guia.
    def test_factura_asociada_revaloriza_solo_las_unidades_de_su_guia(self):
        articulo = Articulo.objects.create(
            sku="GUIA-PMP",
            descripcion="Material preexistente",
            categoria=self.articulo.categoria,
            stock_fisico=5,
            costo_promedio=Decimal("20.00"),
        )
        self.client.force_login(self.usuarios[FINANZAS])
        guia = self.registrar_documento(
            "GUIA_DESPACHO", "GUIA-PMP-1", [
                {"articulo_id": articulo.pk, "cantidad": 5},
            ],
        )
        self.assertEqual(guia.status_code, 201, guia.content)
        self.client.force_login(self.usuarios[BODEGUERO])
        self.assertEqual(self.confirmar(guia.json()["id"]).status_code, 201)
        articulo.refresh_from_db()
        self.assertEqual(articulo.stock_fisico, 10)
        self.assertEqual(articulo.costo_promedio, Decimal("20.00"))

        self.client.force_login(self.usuarios[FINANZAS])
        factura = self.registrar_documento(
            "FACTURA", "FACT-PMP-1", [
                {"articulo_id": articulo.pk, "cantidad": 2, "precio_unitario_neto": "10.00"},
                {"articulo_id": articulo.pk, "cantidad": 3, "precio_unitario_neto": "30.00"},
            ],
            origen=guia.json()["id"],
        )
        self.assertEqual(factura.status_code, 201, factura.content)
        self.client.force_login(self.usuarios[BODEGUERO])
        confirmacion = self.confirmar(factura.json()["id"])
        self.assertEqual(confirmacion.status_code, 201, confirmacion.content)
        self.assertEqual(confirmacion.json()["movimientos"], [])
        articulo.refresh_from_db()
        self.assertEqual(articulo.stock_fisico, 10)
        self.assertEqual(articulo.costo_promedio, Decimal("21.00"))
        self.assertEqual(articulo.ultimo_costo_compra, Decimal("22.00"))

    # Verifica el escenario: nota de credito limita stock e importe y conserva la factura.
    def test_nota_de_credito_limita_stock_e_importe_y_conserva_la_factura(self):
        self.client.force_login(self.usuarios[ADMIN_BODEGA])
        linea = {"articulo_id": self.articulo.pk, "cantidad": 4, "precio_unitario_neto": "100"}
        origen = self.registrar_documento("FACTURA", "ORIGEN", [linea]).json()["id"]
        self.assertEqual(self.confirmar(origen).status_code, 201)
        sin_origen = self.registrar_documento("NOTA_CREDITO", "C-0", [linea])
        self.assertEqual(sin_origen.status_code, 400)
        proveedor_ajeno = EntidadComercial.objects.create(rut="22222222-2", razon_social="Otro proveedor")
        self.assertEqual(self.registrar_documento(
            "NOTA_CREDITO", "C-0", [linea], origen, proveedor_ajeno,
        ).status_code, 400)
        exceso = self.registrar_documento("NOTA_CREDITO", "C-0", [{**linea, "precio_unitario_neto": "101"}], origen)
        self.assertEqual(exceso.status_code, 400)
        lineas_credito = [{**linea, "cantidad": 3}]
        primero = self.registrar_documento("NOTA_CREDITO", "C-1", lineas_credito, origen).json()["id"]
        segundo = self.registrar_documento("NOTA_CREDITO", "C-2", lineas_credito, origen).json()["id"]
        self.assertEqual(self.client.get(reverse("finanzas")).context["resumen"]["total"], Decimal("476.00"))

        self.client.force_login(self.usuarios[BODEGUERO])
        Articulo.objects.filter(pk=self.articulo.pk).update(stock_fisico=2)
        respuesta = self.confirmar(primero)
        self.assertEqual(respuesta.status_code, 409)
        self.assertEqual(respuesta.json()["codigo"], "STOCK_FUERA_DE_RANGO")
        self.assertEqual(FacturaCompra.objects.get(pk=primero).estado_ingreso, "PENDIENTE")
        self.assertFalse(MovimientoCardex.objects.filter(tipo=MovimientoCardex.Tipo.REVERSA).exists())
        Articulo.objects.filter(pk=self.articulo.pk).update(stock_fisico=14)
        respuesta = self.confirmar(primero)
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        self.assertEqual(self.confirmar(primero).json()["codigo"], "INGRESO_YA_CONFIRMADO")
        self.assertEqual(self.confirmar(segundo).json()["codigo"], "DOCUMENTO_INVALIDO")
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 11)
        movimiento = MovimientoCardex.objects.get(tipo=MovimientoCardex.Tipo.REVERSA)
        self.assertEqual(movimiento.stock_resultante, 11)
        self.assertEqual(movimiento.proveedor, self.proveedor)
        self.assertEqual(FacturaCompra.objects.get(pk=origen).detalles.get().cantidad, 4)
        self.client.force_login(self.usuarios[ADMIN_BODEGA])
        self.assertEqual(self.client.get(reverse("finanzas")).context["resumen"]["total"], Decimal("119.00"))

    # Verifica el escenario: factura y confirmacion guardan datos y bloquean un ingreso duplicado.
    def test_factura_y_confirmacion_guardan_datos_y_bloquean_un_ingreso_duplicado(self):
        self.client.force_login(self.usuarios[FINANZAS])
        registro = self.registrar()
        self.assertEqual(registro.status_code, 201)
        datos = registro.json()
        self.assertEqual(datos["detalles"][0]["costo_unitario_neto_final"], "83.79")
        self.assertEqual(datos["subtotal_neto"], "227.58")
        self.assertEqual(datos["iva"], "43.24")
        self.assertEqual(datos["total"], "270.82")
        self.assertEqual(self.registrar().status_code, 409)
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 10)

        self.client.force_login(self.usuarios[BODEGUERO])
        respuesta = self.confirmar(datos["id"])
        self.assertEqual(respuesta.status_code, 201)
        movimientos = respuesta.json()["movimientos"]
        self.assertEqual([movimiento["stock_resultante"] for movimiento in movimientos], [12, 5])
        self.assertEqual([movimiento["tipo"] for movimiento in movimientos], ["INGRESO", "INGRESO"])
        evento = BitacoraAuditoria.objects.get(id_registro=movimientos[0]["id"], entidad="MovimientoCardex")
        self.assertEqual(evento.valor_anterior, {"stock_fisico": 10})
        self.assertEqual(evento.valor_nuevo["factura_id"], datos["id"])
        self.assertEqual(evento.valor_nuevo["detalle_factura_id"], datos["detalles"][0]["id"])
        self.assertEqual(json_util.loads(EnvioCardex.objects.get(pk=movimientos[0]["id"]).documento)["movimiento_id"], movimientos[0]["id"])

        segunda = self.confirmar(datos["id"])
        self.assertEqual(segunda.status_code, 409)
        self.assertEqual(segunda.json()["codigo"], "INGRESO_YA_CONFIRMADO")
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 12)
        self.assertEqual(MovimientoCardex.objects.count(), 2)

    # Verifica el escenario: si falla la segunda linea se revierte toda la confirmacion.
    def test_si_falla_la_segunda_linea_se_revierte_toda_la_confirmacion(self):
        self.client.force_login(self.usuarios[ADMIN_BODEGA])
        factura_id = self.registrar().json()["id"]
        crear_evento = BitacoraAuditoria.objects.create

        # Interrumpe una confirmacion de varias lineas para comprobar la reversion de toda la transaccion.
        def fallar_segunda_linea(**datos):
            if datos["valor_nuevo"]["articulo_id"] == self.otro_articulo.pk:
                raise IntegrityError("Fallo simulado")
            return crear_evento(**datos)

        with (
            patch("apps.compras.views.BitacoraAuditoria.objects.create", side_effect=fallar_segunda_linea),
            self.captureOnCommitCallbacks(execute=True) as callbacks,
            self.assertLogs("apps.compras.views", level="ERROR"),
        ):
            respuesta = self.confirmar(factura_id)
        self.assertEqual(respuesta.status_code, 500)
        self.assertEqual(callbacks, [])
        self.articulo.refresh_from_db()
        self.otro_articulo.refresh_from_db()
        self.assertEqual((self.articulo.stock_fisico, self.otro_articulo.stock_fisico), (10, 2))
        self.assertFalse(MovimientoCardex.objects.exists())
        self.assertFalse(BitacoraAuditoria.objects.exists())
        self.assertEqual(FacturaCompra.objects.get(pk=factura_id).estado_ingreso, FacturaCompra.EstadoIngreso.PENDIENTE)

    # Verifica el escenario: proveedores sesion permisos y facturas historicas.
    def test_proveedores_sesion_permisos_y_facturas_historicas(self):
        self.assertEqual(self.registrar().status_code, 401)
        self.client.force_login(self.usuarios[BODEGUERO])
        self.assertEqual(self.registrar().status_code, 403)
        proveedores = self.client.get(reverse("listar_proveedores"), {"q": "QA"}).json()
        self.assertEqual([proveedor["id"] for proveedor in proveedores], [self.proveedor.pk])
        self.client.force_login(self.usuarios[FINANZAS])
        factura_id = self.registrar().json()["id"]
        self.assertEqual(self.confirmar(factura_id).status_code, 403)
        FacturaCompra.objects.filter(pk=factura_id).update(estado_ingreso=FacturaCompra.EstadoIngreso.HISTORICO)
        self.client.force_login(self.usuarios[BODEGUERO])
        respuesta = self.confirmar(factura_id)
        self.assertEqual(respuesta.status_code, 409)
        self.assertEqual(respuesta.json()["codigo"], "FACTURA_HISTORICA")


    # Verifica el escenario: formulario registra factura y bodega confirma sin duplicar stock.
    def test_formulario_registra_factura_y_bodega_confirma_sin_duplicar_stock(self):
        self.client.force_login(self.usuarios[FINANZAS])
        ruta = reverse("vista_registrar_compra")
        self.assertContains(self.client.get(ruta), "Registrar factura")
        respuesta = self.client.post(ruta, {
            "proveedor_id": self.proveedor.pk, "folio": "FORM-QA", "fecha_emision": "2026-11-22",
            "articulo_id": self.articulo.pk, "cantidad": 2, "precio_unitario_neto": "100.00",
            "descuento_1": "10", "descuento_2": "5",
        })
        self.assertRedirects(respuesta, reverse("compras"))
        factura = FacturaCompra.objects.get(folio="FORM-QA")
        self.assertEqual(factura.estado_ingreso, FacturaCompra.EstadoIngreso.PENDIENTE)
        self.assertEqual(Articulo.objects.get(pk=self.articulo.pk).stock_fisico, 10)

        ruta_ingreso = reverse("vista_confirmar_compra", args=[factura.pk])
        self.assertEqual(self.client.post(ruta_ingreso).status_code, 403)
        self.client.force_login(self.usuarios[BODEGUERO])
        self.assertContains(self.client.get(reverse("compras")), ruta_ingreso)
        self.assertRedirects(self.client.post(ruta_ingreso), reverse("compras"))
        self.assertRedirects(self.client.post(ruta_ingreso), reverse("compras"))
        self.assertEqual(Articulo.objects.get(pk=self.articulo.pk).stock_fisico, 12)

    # Verifica el escenario: excel lee compras reconciliadas y restringe costos.
    def test_excel_lee_compras_reconciliadas_y_restringe_costos(self):
        from io import BytesIO

        from openpyxl import load_workbook

        self.client.force_login(self.usuarios[FINANZAS])
        self.assertEqual(self.registrar().status_code, 201)
        ruta = reverse("articulo_exportar_precios_excel", args=[self.articulo.pk])
        respuesta = self.client.get(ruta)
        self.assertEqual(respuesta.status_code, 200)
        hoja = load_workbook(BytesIO(respuesta.content), read_only=True).active
        self.assertEqual(hoja["B2"].value, "00001")
        self.assertEqual(hoja["F2"].value, 83.79)
        self.client.force_login(self.usuarios[BODEGUERO])
        self.assertEqual(self.client.get(ruta).status_code, 403)

    # Verifica el escenario: boleta independiente prorratea descuento y actualiza pmp.
    def test_boleta_independiente_prorratea_descuento_y_actualiza_pmp(self):
        self.client.force_login(self.usuarios[FINANZAS])
        articulo = Articulo.objects.create(
            sku="BOL-1", descripcion="Material de boleta", categoria=self.articulo.categoria,
        )
        respuesta = self.registrar_documento(
            "BOLETA",
            "BOL-2026-1",
            [{"articulo_id": articulo.pk, "cantidad": 3, "precio_unitario_neto": "10.00"}],
            descuentos_generales="1.00",
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        datos = respuesta.json()
        self.assertIsNone(datos["documento_origen_id"])
        self.assertEqual(datos["subtotal_neto"], "29.00")
        self.assertEqual(datos["iva"], "5.51")
        detalle = DetalleFactura.objects.get(factura_id=datos["id"])
        self.assertEqual(detalle.neto_linea_final, Decimal("29.00"))
        self.assertEqual(detalle.costo_unitario_neto_final, Decimal("9.67"))

        self.client.force_login(self.usuarios[BODEGUERO])
        confirmacion = self.confirmar(datos["id"])
        self.assertEqual(confirmacion.status_code, 201, confirmacion.content)
        articulo.refresh_from_db()
        self.assertEqual(articulo.stock_fisico, 3)
        self.assertEqual(articulo.costo_promedio, Decimal("9.67"))
        self.assertEqual(articulo.ultimo_costo_compra, Decimal("9.67"))
        movimiento = MovimientoCardex.objects.get(articulo=articulo)
        self.assertEqual(movimiento.tipo, MovimientoCardex.Tipo.INGRESO)
        self.assertEqual(movimiento.documento_referencia, "Boleta BOL-2026-1")

    # Verifica el escenario: compras sucesivas ponderan el costo por stock.
    def test_compras_sucesivas_ponderan_el_costo_por_stock(self):
        articulo = Articulo.objects.create(
            sku="PMP-1", descripcion="Material PMP", categoria=self.articulo.categoria,
        )
        self.client.force_login(self.usuarios[FINANZAS])
        primera = self.registrar_documento(
            "FACTURA", "PMP-1", [
                {"articulo_id": articulo.pk, "cantidad": 2, "precio_unitario_neto": "10.00"},
            ],
        )
        self.assertEqual(primera.status_code, 201, primera.content)
        self.client.force_login(self.usuarios[BODEGUERO])
        self.assertEqual(self.confirmar(primera.json()["id"]).status_code, 201)

        self.client.force_login(self.usuarios[FINANZAS])
        segunda = self.registrar_documento(
            "BOLETA", "PMP-2", [
                {"articulo_id": articulo.pk, "cantidad": 2, "precio_unitario_neto": "20.00"},
            ],
        )
        self.assertEqual(segunda.status_code, 201, segunda.content)
        self.client.force_login(self.usuarios[BODEGUERO])
        self.assertEqual(self.confirmar(segunda.json()["id"]).status_code, 201)

        articulo.refresh_from_db()
        self.assertEqual(articulo.stock_fisico, 4)
        self.assertEqual(articulo.costo_promedio, Decimal("15.00"))
        self.assertEqual(articulo.ultimo_costo_compra, Decimal("20.00"))

    # Verifica el escenario: nota credito puede dejar stock en cero sin perder trazabilidad pmp.
    def test_nota_credito_puede_dejar_stock_en_cero_sin_perder_trazabilidad_pmp(self):
        articulo = Articulo.objects.create(
            sku="NC-0", descripcion="Material devuelto", categoria=self.articulo.categoria,
        )
        linea = {"articulo_id": articulo.pk, "cantidad": 3, "precio_unitario_neto": "12.00"}
        self.client.force_login(self.usuarios[FINANZAS])
        origen = self.registrar_documento("FACTURA", "NC-ORIGEN", [linea])
        self.assertEqual(origen.status_code, 201, origen.content)
        self.client.force_login(self.usuarios[BODEGUERO])
        self.assertEqual(self.confirmar(origen.json()["id"]).status_code, 201)

        self.client.force_login(self.usuarios[FINANZAS])
        credito = self.registrar_documento(
            "NOTA_CREDITO", "NC-CERO", [linea], origen=origen.json()["id"],
        )
        self.assertEqual(credito.status_code, 201, credito.content)
        self.client.force_login(self.usuarios[BODEGUERO])
        self.assertEqual(self.confirmar(credito.json()["id"]).status_code, 201)

        articulo.refresh_from_db()
        self.assertEqual(articulo.stock_fisico, 0)
        self.assertEqual(articulo.costo_promedio, Decimal("12.00"))
        self.assertEqual(articulo.ultimo_costo_compra, Decimal("12.00"))
        reversa = MovimientoCardex.objects.get(articulo=articulo, tipo=MovimientoCardex.Tipo.REVERSA)
        self.assertEqual(reversa.stock_resultante, 0)


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class UltimosPreciosTests(TestCase):
    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_user(username="admin-precios")
        cls.admin.groups.add(Group.objects.create(name=ADMIN_BODEGA))
        cls.bodeguero = User.objects.create_user(username="bodega-precios")
        cls.bodeguero.groups.add(Group.objects.create(name=BODEGUERO))
        cls.proveedor = EntidadComercial.objects.create(rut="11111111-1", razon_social="Proveedor QA")
        categoria = Categoria.objects.create(nombre="Repuestos")
        cls.articulo = Articulo.objects.create(sku="QA-1", descripcion="Filtro", categoria=categoria)
        cls.otro_articulo = Articulo.objects.create(sku="QA-2", descripcion="Válvula", categoria=categoria)

    # Crea un documento historico de prueba para comprobar el orden de los precios consultados.
    def crear_compra(self, folio, fecha, articulo, costo, tipo_documento="FACTURA"):
        factura = FacturaCompra.objects.create(
            proveedor=self.proveedor, folio=folio, fecha_emision=fecha,
            tipo_documento=tipo_documento, usuario_registro=self.admin, subtotal_neto=costo, iva=0, total=costo,
        )
        DetalleFactura.objects.create(
            factura=factura, articulo=articulo, cantidad=1,
            precio_unitario_neto=costo, costo_unitario_neto_final=costo,
        )
        return factura

    # Verifica el escenario: de cinco compras devuelve tres facturas distintas en orden.
    def test_de_cinco_compras_devuelve_tres_facturas_distintas_en_orden(self):
        facturas = [self.crear_compra(str(i), fecha, self.articulo, i) for i, fecha in enumerate((
            "2026-11-20", "2026-11-15", "2026-11-19", "2026-11-20", "2026-11-17",
        ), start=1)]
        DetalleFactura.objects.create(
            factura=facturas[3], articulo=self.articulo, cantidad=2,
            precio_unitario_neto=90, costo_unitario_neto_final=80,
        )
        self.crear_compra("NC-1", "2026-11-21", self.articulo, 100, "NOTA_CREDITO")
        otra = self.crear_compra("OTRA", "2026-11-21", self.otro_articulo, 200)

        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse("api_ultimos_precios", args=[self.articulo.pk]))
        self.assertEqual(respuesta.status_code, 200)
        precios = respuesta.json()
        self.assertEqual([precio["factura_id"] for precio in precios], [facturas[3].pk, facturas[0].pk, facturas[2].pk])
        self.assertEqual(precios[0], {
            "factura_id": facturas[3].pk, "folio": "4", "proveedor_id": self.proveedor.pk,
            "fecha_emision": "2026-11-20", "costo_unitario_neto_final": "80.00",
        })
        filtrada = self.client.get(reverse("api_ultimos_precios", args=[self.otro_articulo.pk])).json()
        self.assertEqual([precio["factura_id"] for precio in filtrada], [otra.pk])

        from django.utils import formats
        precio_esperado = formats.number_format(80, decimal_pos=2)
        pagina = self.client.get(reverse("ultimos_precios"), {"articulo": self.articulo.pk})
        self.assertContains(pagina, "Proveedor QA", count=3)
        self.assertContains(pagina, precio_esperado)
        self.assertNotContains(pagina, "Factura NC-1")
        self.assertContains(self.client.get(reverse("catalogo_listar")), "Últimos precios")

        detalle_url = reverse("articulo_detalle", args=[self.articulo.pk])
        detalle = self.client.get(detalle_url)
        self.assertContains(detalle, "Últimos tres precios de compra")
        self.assertContains(detalle, "Proveedor QA", count=3)
        self.assertContains(detalle, precio_esperado)
        self.client.force_login(self.bodeguero)
        self.assertNotContains(self.client.get(detalle_url), "Proveedor QA")

    # Verifica el escenario: consulta sin compras articulo inexistente y permisos.
    def test_consulta_sin_compras_articulo_inexistente_y_permisos(self):
        api = reverse("api_ultimos_precios", args=[self.articulo.pk])
        pagina = reverse("ultimos_precios")
        self.assertEqual(self.client.get(api).status_code, 401)
        self.client.force_login(self.bodeguero)
        self.assertEqual(self.client.get(api).status_code, 403)
        self.assertEqual(self.client.get(pagina).status_code, 403)
        self.assertNotContains(self.client.get(reverse("catalogo_listar")), "Últimos precios")

        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(api).json(), [])
        self.assertContains(self.client.get(pagina, {"articulo": self.articulo.pk}), "aún no tiene compras")
        inexistente = self.client.get(reverse("api_ultimos_precios", args=[self.articulo.pk + 100]))
        self.assertEqual(inexistente.status_code, 404)
