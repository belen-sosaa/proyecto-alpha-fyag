from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError
from django.test import TestCase
from django.urls import reverse

from apps.bodega.models import Articulo, BitacoraAuditoria, Categoria
from apps.empleados.roles import ADMIN_BODEGA, BODEGUERO, FINANZAS, GERENTE, AUDITOR, RRHH, SUPERVISOR, ADMIN_TI
from .models import SolicitudReposicion
from .reposicion import crear_solicitud


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class ReposicionTests(TestCase):
    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    @classmethod
    def setUpTestData(cls):
        cls.usuarios = {}
        for indice, rol in enumerate((ADMIN_BODEGA, BODEGUERO, FINANZAS, GERENTE, AUDITOR, RRHH, SUPERVISOR, ADMIN_TI)):
            usuario = get_user_model().objects.create_user(username=f"reposicion{indice}")
            usuario.groups.add(Group.objects.create(name=rol))
            cls.usuarios[rol] = usuario
        categoria = Categoria.objects.create(nombre="Repuestos")
        cls.articulo = Articulo.objects.create(
            sku="REP", descripcion="Repuesto", codigo_barras="0012345678905", categoria=categoria,
            stock_fisico=3, stock_minimo=5, stock_critico=2,
        )

    # Crea el registro base que necesita el escenario de prueba sin repetir su preparacion.
    def crear(self):
        self.client.force_login(self.usuarios[ADMIN_BODEGA])
        return self.client.post(reverse("reposicion_crear"), {"articulo": self.articulo.pk, "cantidad": 12, "motivo": "Reponer bodega"})

    # Verifica el escenario: flujo completo aprobacion y doble envio.
    def test_flujo_completo_aprobacion_y_doble_envio(self):
        self.assertRedirects(self.crear(), reverse("reposiciones"))
        solicitud = SolicitudReposicion.objects.get()
        self.assertEqual(solicitud.estado, "PENDIENTE")
        self.assertEqual(self.crear().status_code, 200)
        self.assertEqual(SolicitudReposicion.objects.count(), 1)
        self.client.force_login(self.usuarios[FINANZAS])
        url = reverse("reposicion_resolver", args=[solicitud.pk])
        self.assertRedirects(self.client.post(url, {"estado": "APROBADA", "motivo": "Compra autorizada"}), reverse("reposiciones"))
        respuesta = self.client.post(url, {"estado": "RECHAZADA", "motivo": "Segundo clic"})
        self.assertContains(respuesta, "ya fue resuelta")
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, "APROBADA")
        self.assertEqual(solicitud.responsable_decision, self.usuarios[FINANZAS])
        self.assertIsNotNone(solicitud.fecha_decision)
        self.assertEqual(BitacoraAuditoria.objects.filter(entidad="SolicitudReposicion").count(), 2)
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.stock_fisico, 3)
        self.assertContains(self.client.get(reverse("reposiciones")), "Compra autorizada")

    # Verifica el escenario: rechazo requiere motivo y conserva responsable.
    def test_rechazo_requiere_motivo_y_conserva_responsable(self):
        self.crear()
        solicitud = SolicitudReposicion.objects.get()
        self.client.force_login(self.usuarios[FINANZAS])
        url = reverse("reposicion_resolver", args=[solicitud.pk])
        self.assertEqual(self.client.post(url, {"estado": "RECHAZADA", "motivo": "  "}).status_code, 200)
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, "PENDIENTE")
        self.assertRedirects(self.client.post(url, {"estado": "RECHAZADA", "motivo": "Pedido existente"}), reverse("reposiciones"))
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, "RECHAZADA")

    # Verifica el escenario: permisos y alertas.
    def test_permisos_y_alertas(self):
        self.crear()
        solicitud = SolicitudReposicion.objects.get()
        for rol, usuario in self.usuarios.items():
            with self.subTest(rol=rol):
                self.client.force_login(usuario)
                solicita = rol == ADMIN_BODEGA
                resuelve = rol in (FINANZAS, GERENTE)
                self.assertEqual(self.client.get(reverse("reposicion_crear")).status_code, 200 if solicita else 403)
                self.assertEqual(self.client.get(reverse("reposicion_resolver", args=[solicitud.pk])).status_code, 200 if resuelve else 403)
                self.assertEqual(self.client.get(reverse("reposiciones")).status_code, 200 if solicita or resuelve else 403)
                inicio = self.client.get(reverse("inicio"))
                enlace = f'{reverse("reposicion_crear")}?articulo={self.articulo.pk}'
                if solicita:
                    self.assertContains(inicio, enlace)
                else:
                    self.assertNotContains(inicio, enlace)
                    cantidad_anterior = SolicitudReposicion.objects.count()
                    self.assertEqual(self.client.post(reverse("reposicion_crear"), {
                        "articulo": self.articulo.pk, "cantidad": 12,
                    }).status_code, 403)
                    with self.assertRaises(PermissionDenied):
                        crear_solicitud(usuario, {"articulo": self.articulo, "cantidad": 12, "motivo": ""})
                    self.assertEqual(SolicitudReposicion.objects.count(), cantidad_anterior)

    # Verifica el escenario: stock normal y cantidad invalida no crean solicitud.
    def test_stock_normal_y_cantidad_invalida_no_crean_solicitud(self):
        self.client.force_login(self.usuarios[ADMIN_BODEGA])
        url = reverse("reposicion_crear")
        self.assertEqual(self.client.post(url, {"articulo": self.articulo.pk, "cantidad": 0}).status_code, 200)
        Articulo.objects.filter(pk=self.articulo.pk).update(stock_fisico=100)
        self.assertEqual(self.crear().status_code, 200)
        self.assertFalse(SolicitudReposicion.objects.exists())

    # Verifica el escenario: fallo de bitacora revierte solicitud y decision.
    def test_fallo_de_bitacora_revierte_solicitud_y_decision(self):
        with patch("apps.compras.reposicion.BitacoraAuditoria.objects.create", side_effect=IntegrityError), self.assertLogs("apps.compras.reposicion", level="ERROR"):
            self.assertEqual(self.crear().status_code, 200)
        self.assertFalse(SolicitudReposicion.objects.exists())
        self.crear()
        solicitud = SolicitudReposicion.objects.get()
        self.client.force_login(self.usuarios[FINANZAS])
        with patch("apps.compras.reposicion.BitacoraAuditoria.objects.create", side_effect=IntegrityError), self.assertLogs("apps.compras.reposicion", level="ERROR"):
            self.client.post(reverse("reposicion_resolver", args=[solicitud.pk]), {"estado": "APROBADA", "motivo": "Autorizar"})
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, "PENDIENTE")
        self.assertIsNone(solicitud.fecha_decision)

    # Verifica el escenario: finanzas escanea articulo en formulario compra.
    def test_finanzas_escanea_articulo_en_formulario_compra(self):
        for rol in (FINANZAS, ADMIN_BODEGA, GERENTE):
            self.client.force_login(self.usuarios[rol])
            pagina = self.client.get(reverse("vista_registrar_compra"))
            self.assertContains(pagina, 'id="lector-codigo"')
            self.assertContains(pagina, 'data-selector-articulo="id_detalles-0-articulo_id"')
            respuesta = self.client.get(reverse("articulo_por_codigo"), {"codigo": self.articulo.codigo_barras})
            self.assertEqual(respuesta.json()["id"], self.articulo.pk)
        self.client.force_login(self.usuarios[RRHH])
        self.assertEqual(self.client.get(reverse("articulo_por_codigo"), {"codigo": self.articulo.codigo_barras}).status_code, 403)
