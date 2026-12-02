from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import TestCase
from django.urls import reverse

from apps.empleados.roles import ADMIN_BODEGA, BODEGUERO, FINANZAS, GERENTE, AUDITOR
from .views import _guardar_conteo
from .views import StockInsuficiente, _guardar_ajuste
from .models import Articulo, BitacoraAuditoria, Categoria, MovimientoCardex, Obra, RegularizacionConteo, CorreccionMovimiento
from .regularizacion import regularizar_detalle, corregir_movimiento


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class RegularizacionTests(TestCase):
    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    @classmethod
    def setUpTestData(cls):
        cls.usuarios = {}
        for indice, rol in enumerate((ADMIN_BODEGA, BODEGUERO, FINANZAS, GERENTE, AUDITOR)):
            usuario = get_user_model().objects.create_user(username=f"regularizacion{indice}")
            usuario.groups.add(Group.objects.create(name=rol))
            cls.usuarios[rol] = usuario
        categoria = Categoria.objects.create(nombre="Insumos")
        cls.articulo = Articulo.objects.create(sku="REG", descripcion="Válvula", categoria=categoria, stock_fisico=10)

    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    def setUp(self):
        self.admin = self.usuarios[ADMIN_BODEGA]
        self.client.force_login(self.admin)

    # Registra un conteo de prueba para obtener la diferencia que se intentara regularizar.
    def contar(self, cantidad):
        conteo, detalles = _guardar_conteo(self.usuarios[BODEGUERO], [(self.articulo.pk, cantidad)], "Conteo de prueba")
        return conteo, detalles[0]

    # Verifica el escenario: regularizacion respeta movimientos posteriores y no duplica.
    def test_regularizacion_respeta_movimientos_posteriores_y_no_duplica(self):
        conteo, detalle = self.contar(8)
        Articulo.objects.filter(pk=self.articulo.pk).update(stock_fisico=15)
        url = reverse("regularizar_discrepancia", args=[detalle.pk])
        self.assertRedirects(self.client.post(url, {"motivo": "Diferencia verificada"}), reverse("discrepancias_conteo", args=[conteo.pk]))
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 13)
        registro = RegularizacionConteo.objects.get(detalle=detalle)
        self.assertEqual(registro.movimiento.conteo_origen, conteo)
        self.assertEqual(registro.movimiento.usuario, self.admin)
        self.assertEqual(self.client.post(url, {"motivo": "Reintento"}).status_code, 200)
        self.assertEqual(MovimientoCardex.objects.count(), 1)
        self.assertContains(self.client.get(reverse("discrepancias_conteo", args=[conteo.pk])), f"Ajuste #{registro.movimiento_id}")
        self.assertContains(self.client.get(reverse("detalle_movimiento", args=[registro.movimiento_id])), "Ver conteo de origen")

    # Verifica el escenario: regularizacion no deja stock negativo ni consume comprometido.
    def test_regularizacion_no_deja_stock_negativo_ni_consume_comprometido(self):
        _, detalle = self.contar(0)
        Articulo.objects.filter(pk=self.articulo.pk).update(stock_comprometido=1)
        with self.assertRaises(StockInsuficiente):
            regularizar_detalle(self.admin, detalle.pk, "Verificado")
        self.assertFalse(RegularizacionConteo.objects.exists())
        self.assertFalse(MovimientoCardex.objects.exists())
        self.assertEqual(Articulo.objects.get(pk=self.articulo.pk).stock_fisico, 10)

    # Verifica el escenario: conteos superpuestos no aplican la misma diferencia.
    def test_conteos_superpuestos_no_aplican_la_misma_diferencia(self):
        _, primero = self.contar(8)
        _, segundo = self.contar(8)
        regularizar_detalle(self.admin, segundo.pk, "Aprobado")
        with self.assertRaisesMessage(ValidationError, "Otro conteo"):
            regularizar_detalle(self.admin, primero.pk, "Aprobado")

    # Verifica el escenario: discrepancia positiva y permisos.
    def test_discrepancia_positiva_y_permisos(self):
        conteo, detalle = self.contar(12)
        for rol in (BODEGUERO, FINANZAS, AUDITOR):
            self.client.force_login(self.usuarios[rol])
            self.assertEqual(self.client.post(reverse("regularizar_discrepancia", args=[detalle.pk]), {"motivo": "No autorizado"}).status_code, 403)
        self.client.force_login(self.usuarios[GERENTE])
        self.assertRedirects(self.client.post(reverse("regularizar_discrepancia", args=[detalle.pk]), {"motivo": "Verificado"}), reverse("discrepancias_conteo", args=[conteo.pk]))
        self.assertEqual(Articulo.objects.get(pk=self.articulo.pk).stock_fisico, 12)

    # Verifica el escenario: fallo de vinculo revierte ajuste y auditoria.
    def test_fallo_de_vinculo_revierte_ajuste_y_auditoria(self):
        _, detalle = self.contar(8)
        eventos = BitacoraAuditoria.objects.count()
        with patch("apps.bodega.regularizacion.RegularizacionConteo.objects.create", side_effect=IntegrityError), self.assertRaises(IntegrityError):
            regularizar_detalle(self.admin, detalle.pk, "Verificado")
        self.assertEqual(Articulo.objects.get(pk=self.articulo.pk).stock_fisico, 10)
        self.assertFalse(MovimientoCardex.objects.exists())
        self.assertEqual(BitacoraAuditoria.objects.count(), eventos)

    # Verifica el escenario: correccion de despacho conserva original y actualiza obra.
    def test_correccion_de_despacho_conserva_original_y_actualiza_obra(self):
        obra = Obra.objects.create(nombre="Planta", costo_materiales=Decimal("100"))
        original = MovimientoCardex.objects.create(
            tipo="DESPACHO", articulo=self.articulo, obra=obra, cantidad=5,
            usuario=self.admin, stock_resultante=10, costo_unitario=Decimal("20"),
        )
        url = reverse("detalle_movimiento", args=[original.pk])
        self.assertEqual(self.client.post(url, {"cantidad_correcta": 3, "motivo": "Se entregaron tres unidades"}).status_code, 302)
        correccion = CorreccionMovimiento.objects.get(original=original)
        original.refresh_from_db()
        obra.refresh_from_db()
        self.articulo.refresh_from_db()
        self.assertEqual(original.cantidad, 5)
        self.assertEqual(original.stock_resultante, 10)
        self.assertEqual(self.articulo.stock_fisico, 12)
        self.assertEqual(obra.costo_materiales, Decimal("60"))
        self.assertContains(self.client.get(url), f"ajuste compensatorio #{correccion.compensacion_id}")
        self.assertContains(self.client.get(reverse("detalle_movimiento", args=[correccion.compensacion_id])), f"original #{original.pk}")
        self.client.post(url, {"cantidad_correcta": 3, "motivo": "Segundo clic"})
        self.assertEqual(CorreccionMovimiento.objects.count(), 1)
        self.assertEqual(MovimientoCardex.objects.count(), 2)

    # Verifica el escenario: compensar ingreso y ajuste historico.
    def test_compensar_ingreso_y_ajuste_historico(self):
        ingreso = MovimientoCardex.objects.create(tipo="INGRESO", articulo=self.articulo, cantidad=4, usuario=self.admin, stock_resultante=10)
        corregir_movimiento(self.admin, ingreso.pk, 0, "Ingreso duplicado")
        self.assertEqual(Articulo.objects.get(pk=self.articulo.pk).stock_fisico, 6)
        ajuste = _guardar_ajuste(self.admin, {"articulo_id": self.articulo, "sentido": "DISMINUCION", "cantidad": 2, "justificacion": "Ajuste original"})
        corregir_movimiento(self.admin, ajuste.pk, 0, "Corregir ajuste")
        self.assertEqual(Articulo.objects.get(pk=self.articulo.pk).stock_fisico, 6)

    # Verifica el escenario: correccion valida stock y permiso.
    def test_correccion_valida_stock_y_permiso(self):
        original = MovimientoCardex.objects.create(tipo="INGRESO", articulo=self.articulo, cantidad=20, usuario=self.admin, stock_resultante=20)
        with self.assertRaises(StockInsuficiente):
            corregir_movimiento(self.admin, original.pk, 0, "Corregir")
        self.assertFalse(CorreccionMovimiento.objects.exists())
        for rol in (BODEGUERO, FINANZAS, AUDITOR):
            self.client.force_login(self.usuarios[rol])
            self.assertEqual(self.client.post(reverse("detalle_movimiento", args=[original.pk]), {"cantidad_correcta": 0, "motivo": "Corregir"}).status_code, 403)

    # Verifica el escenario: fallo de correccion revierte stock y costos.
    def test_fallo_de_correccion_revierte_stock_y_costos(self):
        obra = Obra.objects.create(nombre="Planta", costo_materiales=Decimal("100"))
        original = MovimientoCardex.objects.create(tipo="DESPACHO", obra=obra, articulo=self.articulo, cantidad=5, usuario=self.admin, stock_resultante=10, costo_unitario=20)
        with patch("apps.bodega.regularizacion.CorreccionMovimiento.objects.create", side_effect=IntegrityError), self.assertRaises(IntegrityError):
            corregir_movimiento(self.admin, original.pk, 0, "Corregir")
        obra.refresh_from_db()
        self.assertEqual(obra.costo_materiales, 100)
        self.assertEqual(Articulo.objects.get(pk=self.articulo.pk).stock_fisico, 10)
        self.assertEqual(MovimientoCardex.objects.count(), 1)
