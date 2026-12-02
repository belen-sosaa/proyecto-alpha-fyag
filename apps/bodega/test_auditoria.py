from io import BytesIO
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from apps.empleados.roles import ADMIN_BODEGA, AUDITOR, BODEGUERO, FINANZAS, GERENTE, RRHH, SUPERVISOR
from .models import BitacoraAuditoria


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class AuditoriaTests(TestCase):
    # Verifica el escenario: acceso a consulta y exportacion por rol.
    def test_acceso_a_consulta_y_exportacion_por_rol(self):
        rutas = [reverse("auditoria"), reverse("auditoria_exportar")]
        for ruta in rutas:
            self.assertEqual(self.client.get(ruta).status_code, 302)

        for rol in (GERENTE, AUDITOR, ADMIN_BODEGA, FINANZAS, BODEGUERO, SUPERVISOR, RRHH):
            with self.subTest(rol=rol):
                usuario = get_user_model().objects.create_user(username=rol)
                usuario.groups.add(Group.objects.create(name=rol))
                self.client.force_login(usuario)
                esperado = 200 if rol in (GERENTE, AUDITOR, ADMIN_BODEGA, FINANZAS) else 403
                for ruta in rutas:
                    self.assertEqual(self.client.get(ruta).status_code, esperado)

    # Verifica el escenario: filtros coinciden en pantalla y excel.
    def test_filtros_coinciden_en_pantalla_y_excel(self):
        usuario = get_user_model().objects.create_user(username="auditor-operativo")
        usuario.groups.add(Group.objects.create(name=AUDITOR))
        self.client.force_login(usuario)
        BitacoraAuditoria.objects.create(
            usuario=usuario, accion="LOGIN_FALLIDO", entidad="InicioSesion", id_registro=usuario.pk,
            detalle="Intento rechazado de prueba.",
        )
        BitacoraAuditoria.objects.create(
            usuario=usuario, accion="CREAR", entidad="Articulo", id_registro=1, detalle="Creación de prueba.",
        )
        fecha = timezone.localdate(timezone=ZoneInfo("America/Santiago"))
        filtros = {"fecha_desde": fecha, "fecha_hasta": fecha, "usuario": "operativo", "evento": "LOGIN_FALLIDO"}
        respuesta = self.client.get(reverse("auditoria"), filtros)
        self.assertContains(respuesta, "Intento rechazado de prueba.")
        self.assertNotContains(respuesta, "Creación de prueba.")
        respuesta = self.client.get(reverse("auditoria_exportar"), filtros)
        self.assertEqual(respuesta.status_code, 200)
        with BytesIO(respuesta.content) as archivo:
            libro = load_workbook(archivo)
            filas = list(libro.active.values)
            libro.close()
        self.assertEqual([fila[5] for fila in filas[6:]], ["Intento rechazado de prueba."])
        self.assertEqual(self.client.get(reverse("auditoria_exportar"), {"fecha_desde": "x"}).status_code, 400)

    # Verifica el escenario: editar grupos desde admin registra actor y roles.
    def test_editar_grupos_desde_admin_registra_actor_y_roles(self):
        admin = get_user_model().objects.create_superuser(username="admin-roles")
        usuario = get_user_model().objects.create_user(username="usuario-roles")
        anterior = Group.objects.create(name=BODEGUERO)
        nuevo = Group.objects.create(name=ADMIN_BODEGA)
        usuario.groups.add(anterior)
        self.client.force_login(admin)
        respuesta = self.client.post(reverse("admin:auth_user_change", args=[usuario.pk]), {
            "username": usuario.username, "is_active": "on", "groups": [nuevo.pk],
            "date_joined_0": "2026-11-29", "date_joined_1": "12:00:00", "_save": "Guardar",
        })
        self.assertEqual(respuesta.status_code, 302)
        evento = BitacoraAuditoria.objects.get(accion="CAMBIO_ROL")
        self.assertEqual(evento.usuario, admin)
        self.assertEqual(evento.id_registro, usuario.pk)
        self.assertEqual(evento.valor_anterior, {"roles": [BODEGUERO]})
        self.assertEqual(evento.valor_nuevo, {"roles": [ADMIN_BODEGA]})
