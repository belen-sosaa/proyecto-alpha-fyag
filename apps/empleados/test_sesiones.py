from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth import get_user_model, SESSION_KEY
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.db import IntegrityError
from django.test import TestCase, Client
from django.urls import reverse
from django.utils import timezone

from apps.bodega.models import BitacoraAuditoria
from .models import ActividadSesion
from .roles import GERENTE
from .sesiones import comprobar, huella


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class InactividadTests(TestCase):
    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    def setUp(self):
        self.usuario = get_user_model().objects.create_user(username="sesion", password="ClavePrueba123!")
        grupo, _ = Group.objects.get_or_create(name=GERENTE)
        self.usuario.groups.add(grupo)
        self.client.force_login(self.usuario)
        self.clave = self.client.session.session_key
        self.registro = ActividadSesion.objects.get(pk=huella(self.clave))
        self.inicio = self.registro.ultima_actividad
        self.url = reverse("actividad_sesion")

    # Consulta solo las expiraciones de sesion para comprobar que la auditoria no se duplique.
    def eventos(self):
        return BitacoraAuditoria.objects.filter(accion="SESION_EXPIRADA")

    # Verifica el escenario: actividad real renueva y sondeo no.
    def test_actividad_real_renueva_y_sondeo_no(self):
        with patch("apps.empleados.sesiones.timezone.now", return_value=self.inicio + timedelta(seconds=500)):
            self.assertEqual(self.client.get(self.url).status_code, 200)
            self.registro.refresh_from_db()
            self.assertEqual(self.registro.ultima_actividad, self.inicio)
            self.assertEqual(self.client.post(self.url).status_code, 200)
            self.registro.refresh_from_db()
            self.assertEqual(self.registro.ultima_actividad, self.inicio + timedelta(seconds=500))
        with patch("apps.empleados.sesiones.timezone.now", return_value=self.inicio + timedelta(seconds=1000)):
            self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertFalse(self.eventos().exists())

    # Verifica el escenario: limite exacto bloquea post y registra una vez.
    def test_limite_exacto_bloquea_post_y_registra_una_vez(self):
        with patch("apps.empleados.sesiones.timezone.now", return_value=self.inicio + timedelta(seconds=900)):
            self.assertEqual(self.client.post(self.url).status_code, 401)
            comprobar(self.registro.pk)
            self.assertEqual(self.client.post(self.url).status_code, 401)
        self.assertNotIn(SESSION_KEY, self.client.session)
        evento = self.eventos().get()
        self.assertEqual(evento.usuario, self.usuario)
        self.assertEqual(evento.valor_nuevo["motivo"], "inactividad")
        self.assertNotIn(self.clave, str(evento.valor_nuevo) + evento.detalle)
        self.assertNotIn("ClavePrueba", str(evento.valor_nuevo) + evento.detalle)

    # Verifica el escenario: redireccion mensaje y no cache.
    def test_redireccion_mensaje_y_no_cache(self):
        ActividadSesion.objects.filter(pk=self.registro.pk).update(ultima_actividad=timezone.now()-timedelta(minutes=16))
        respuesta = self.client.get(reverse("inicio"))
        self.assertEqual(respuesta.url, reverse("login") + "?sesion=expirada")
        self.assertIn("no-store", respuesta.headers["Cache-Control"])
        self.assertContains(self.client.get(respuesta.url), "inactividad")

    # Verifica el escenario: comando sin navegador y dos ejecuciones.
    def test_comando_sin_navegador_y_dos_ejecuciones(self):
        ActividadSesion.objects.filter(pk=self.registro.pk).update(ultima_actividad=timezone.now()-timedelta(minutes=16))
        for _ in range(2):
            call_command("expirar_sesiones", stdout=StringIO())
        self.assertEqual(self.eventos().count(), 1)
        self.assertEqual(self.client.get(self.url).status_code, 401)
        self.assertEqual(self.eventos().count(), 1)

    # Verifica el escenario: salida manual no genera expiracion.
    def test_salida_manual_no_genera_expiracion(self):
        self.client.logout()
        with patch("apps.empleados.sesiones.timezone.now", return_value=self.inicio + timedelta(hours=1)):
            call_command("expirar_sesiones", stdout=StringIO())
        self.assertFalse(self.eventos().exists())

    # Verifica el escenario: post de actividad requiere csrf.
    def test_post_de_actividad_requiere_csrf(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.usuario)
        registro = ActividadSesion.objects.get(pk=huella(cliente.session.session_key))
        anterior = timezone.now() - timedelta(seconds=100)
        ActividadSesion.objects.filter(pk=registro.pk).update(ultima_actividad=anterior)
        self.assertEqual(cliente.post(self.url).status_code, 403)
        registro.refresh_from_db()
        self.assertEqual(registro.ultima_actividad, anterior)

    # Verifica el escenario: otro dispositivo no se cierra.
    def test_otro_dispositivo_no_se_cierra(self):
        otro = Client()
        otro.force_login(self.usuario)
        ActividadSesion.objects.filter(pk=self.registro.pk).update(ultima_actividad=timezone.now()-timedelta(minutes=16))
        self.assertEqual(self.client.get(self.url).status_code, 401)
        self.assertEqual(otro.get(self.url).status_code, 200)

    # Verifica el escenario: fallo auditoria no cierra registro sin evento.
    def test_fallo_auditoria_no_cierra_registro_sin_evento(self):
        ActividadSesion.objects.filter(pk=self.registro.pk).update(ultima_actividad=timezone.now()-timedelta(minutes=16))
        with patch("apps.empleados.sesiones.BitacoraAuditoria.objects.create", side_effect=IntegrityError):
            with self.assertRaises(IntegrityError):
                comprobar(self.registro.pk)
        self.registro.refresh_from_db()
        self.assertFalse(self.registro.cerrada)
        self.assertFalse(self.eventos().exists())


    # Verifica el escenario: pagina incluye plazo validado sin solicitud adicional.
    def test_pagina_incluye_plazo_validado_sin_solicitud_adicional(self):
        respuesta = self.client.get(reverse("inicio"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertRegex(respuesta.content.decode(), r'data-restante="[0-9]+"')
        restante = respuesta.wsgi_request.sesion_restante
        self.assertGreater(restante, 0)
        self.assertLessEqual(restante, 900)
