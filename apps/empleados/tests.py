from io import BytesIO
import re
import tempfile

from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.models import Group
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from apps.bodega.models import BitacoraAuditoria
from .models import PerfilUsuario
from .roles import ADMIN_TI, FINANZAS, GERENTE, RRHH, BODEGUERO, rol_principal

from .models import Empleado


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class RecursosHumanosTests(TestCase):
    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    @classmethod
    def setUpTestData(cls):
        cls.usuarios = {}
        for indice, rol in enumerate((RRHH, GERENTE, ADMIN_TI, FINANZAS)):
            usuario = get_user_model().objects.create_user(username=f"cuenta_{indice}", password="clave-de-prueba")
            usuario.groups.add(Group.objects.create(name=rol))
            cls.usuarios[rol] = usuario
        PerfilUsuario.objects.create(usuario=cls.usuarios[RRHH], rut="11.111.118-9")

    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    def setUp(self):
        self.datos = {
            "rol": BODEGUERO, "password": "Acceso-Inicial-739!",
            "rut": "11.111.111-1", "nombres": "Andrea", "apellidos": "Pruebas", "cargo": "Técnico",
            "correo": "empleado@example.com", "fecha_ingreso": "2026-11-01",
            "tipo_contrato": "Plazo fijo", "fecha_termino_contrato": "2027-01-01", "activo": "on",
        }

    # Verifica el escenario: acceso por rut y gestion de ficha.
    def test_acceso_por_rut_y_gestion_de_ficha(self):
        listado = reverse("empleados:empleados")
        self.assertRedirects(
            self.client.post(reverse("login"), {"rut": "11.111.118-9", "password": "clave-de-prueba"}),
            reverse("inicio"),
        )
        pagina = self.client.get(listado)
        self.assertContains(pagina, "<h1>Empleados</h1>", html=True)
        self.assertEqual(pagina.context["modulo_actual"]["nombre"], "Empleados")
        respuesta = self.client.post(reverse("empleados:crear"), self.datos)
        empleado = Empleado.objects.get(rut="11111111-1")
        detalle = reverse("empleados:detalle", args=[empleado.pk])
        self.assertRedirects(respuesta, detalle)
        self.assertContains(self.client.get(listado, {"q": "11.111.111-1"}), "Andrea Pruebas")
        self.assertContains(self.client.get(listado, {"q": "Andrea Pruebas"}), "Andrea Pruebas")
        self.assertRedirects(self.client.post(reverse("empleados:editar", args=[empleado.pk]), {
            **self.datos, "cargo": "Supervisora", "activo": "",
        }), detalle)
        empleado.refresh_from_db()
        self.assertFalse(empleado.activo)
        self.assertEqual(empleado.cargo, "Supervisora")
        usuario = PerfilUsuario.objects.get(rut=empleado.rut).usuario
        usuario.refresh_from_db()
        self.assertFalse(usuario.is_active)
        self.assertEqual(get_user_model().objects.count(), 5)

    # Verifica el escenario: ficha inactiva bloquea login y sesion existente.
    def test_ficha_inactiva_bloquea_login_y_sesion_existente(self):
        self.client.force_login(self.usuarios[RRHH])
        self.client.post(reverse("empleados:crear"), self.datos)
        empleado = Empleado.objects.get(rut="11111111-1")
        cuenta_empleado = Client()
        self.assertRedirects(cuenta_empleado.post(reverse("login"), {
            "rut": self.datos["rut"], "password": self.datos["password"],
        }), reverse("inicio"))

        respuesta = self.client.post(reverse("empleados:editar", args=[empleado.pk]), {
            **self.datos, "activo": "",
        })
        self.assertEqual(respuesta.status_code, 302)

        respuesta_sesion = cuenta_empleado.get(reverse("inicio"))
        self.assertEqual(respuesta_sesion.status_code, 302)
        self.assertTrue(respuesta_sesion.url.startswith(reverse("login")))
        respuesta_login = Client().post(reverse("login"), {
            "rut": self.datos["rut"], "password": self.datos["password"],
        })
        self.assertEqual(respuesta_login.status_code, 200)
        self.assertContains(respuesta_login, "cuenta inactiva")

    # Verifica el escenario: autenticar rut bloquea ficha inactiva aunque usuario siga activo.
    def test_autenticar_rut_bloquea_ficha_inactiva_aunque_usuario_siga_activo(self):
        self.client.force_login(self.usuarios[RRHH])
        self.client.post(reverse("empleados:crear"), self.datos)
        empleado = Empleado.objects.get(rut="11111111-1")
        usuario = PerfilUsuario.objects.get(rut=empleado.rut).usuario
        Empleado.objects.filter(pk=empleado.pk).update(activo=False)

        respuesta = Client().post(reverse("login"), {
            "rut": self.datos["rut"], "password": self.datos["password"],
        })

        usuario.refresh_from_db()
        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(usuario.is_active)

    # Verifica el escenario: permisos de consulta y edicion.
    def test_permisos_de_consulta_y_edicion(self):
        empleado = Empleado.objects.create(
            rut="11111111-1", nombres="Persona", apellidos="Prueba", cargo="Técnico", fecha_ingreso="2026-11-01",
        )
        detalle = reverse("empleados:detalle", args=[empleado.pk])
        editar = reverse("empleados:editar", args=[empleado.pk])
        self.assertEqual(self.client.get(detalle).status_code, 302)
        self.client.force_login(self.usuarios[GERENTE])
        respuesta = self.client.get(detalle)
        self.assertContains(respuesta, "Persona Prueba")
        self.assertContains(respuesta, editar)
        self.assertRedirects(self.client.post(editar, self.datos), detalle)
        for rol in (ADMIN_TI, FINANZAS):
            with self.subTest(rol=rol):
                self.client.force_login(self.usuarios[rol])
                self.assertEqual(self.client.get(detalle).status_code, 403)
                self.assertEqual(self.client.post(reverse("empleados:crear"), self.datos).status_code, 403)

    # Verifica el escenario: rechaza rut duplicado y fechas invertidas.
    def test_rechaza_rut_duplicado_y_fechas_invertidas(self):
        self.client.force_login(self.usuarios[RRHH])
        nueva = reverse("empleados:crear")
        respuesta = self.client.post(nueva, {**self.datos, "fecha_termino_contrato": "2026-10-01"})
        self.assertContains(respuesta, "El término debe ser igual o posterior")
        self.assertFalse(Empleado.objects.exists())
        self.client.post(nueva, self.datos)
        duplicado = self.client.post(nueva, {**self.datos, "rut": "11111111-1"})
        self.assertEqual(duplicado.status_code, 200)

    # Verifica el escenario: alta con acceso y edicion sin duplicar usuario.
    def test_alta_con_acceso_y_edicion_sin_duplicar_usuario(self):
        self.client.force_login(self.usuarios[RRHH])
        respuesta = self.client.post(reverse("empleados:crear"), self.datos)
        empleado = Empleado.objects.get(rut="11111111-1")
        self.assertRedirects(respuesta, reverse("empleados:detalle", args=[empleado.pk]))
        perfil = PerfilUsuario.objects.get(rut=empleado.rut)
        usuario = authenticate(username=empleado.rut, password=self.datos["password"])
        self.assertEqual(usuario, perfil.usuario)
        self.assertEqual(rol_principal(usuario), BODEGUERO)
        login = Client()
        self.assertRedirects(login.post(reverse("login"), {
            "rut": self.datos["rut"], "password": self.datos["password"],
        }), reverse("inicio"))
        cantidad = get_user_model().objects.count()
        editar = reverse("empleados:editar", args=[empleado.pk])
        self.assertEqual(self.client.post(editar, {
            **self.datos, "rol": FINANZAS, "password": "",
        }).status_code, 302)
        usuario.refresh_from_db()
        self.assertEqual(get_user_model().objects.count(), cantidad)
        self.assertTrue(usuario.check_password(self.datos["password"]))
        self.assertEqual(rol_principal(usuario), FINANZAS)
        self.assertEqual(self.client.post(editar, {
            **self.datos, "rol": FINANZAS, "password": "Nueva-Clave-827!",
            "rut": "11111112-K",
        }).status_code, 302)
        perfil.refresh_from_db()
        usuario.refresh_from_db()
        self.assertEqual(perfil.rut, "11111112-K")
        self.assertTrue(usuario.check_password("Nueva-Clave-827!"))

    # Verifica el escenario: error al crear perfil revierte ficha y usuario.
    def test_error_al_crear_perfil_revierte_ficha_y_usuario(self):
        from unittest.mock import patch
        from django.db import IntegrityError

        self.client.force_login(self.usuarios[GERENTE])
        cantidad = get_user_model().objects.count()
        with patch("apps.empleados.forms.PerfilUsuario.objects.create", side_effect=IntegrityError):
            respuesta = self.client.post(reverse("empleados:crear"), self.datos)
        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(Empleado.objects.exists())
        self.assertEqual(get_user_model().objects.count(), cantidad)

    # Verifica el escenario: cuenta preexistente con otro rut no se sobrescribe.
    def test_cuenta_preexistente_con_otro_rut_no_se_sobrescribe(self):
        self.client.force_login(self.usuarios[RRHH])
        usuario = get_user_model().objects.create_user(username="11111111-1", password="Original-982!")
        respuesta = self.client.post(reverse("empleados:crear"), self.datos)
        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(Empleado.objects.exists())
        usuario.refresh_from_db()
        self.assertTrue(usuario.check_password("Original-982!"))


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class AccesoCsrfTests(TestCase):
    # Verifica el escenario: formulario desactualizado permite reintentar con un token valido.
    def test_formulario_desactualizado_permite_reintentar_con_un_token_valido(self):
        usuario = get_user_model().objects.create_user(
            username="seguridad_login",
            password="clave-de-prueba",
        )
        perfil = PerfilUsuario.objects.create(usuario=usuario, rut="11.111.111-1")
        cliente = Client(enforce_csrf_checks=True)
        login = reverse("login")
        formulario = cliente.get(login)
        token = re.search(
            rb'name="csrfmiddlewaretoken" value="([^"]+)"',
            formulario.content,
        )[1].decode()
        credenciales = {
            "rut": perfil.rut,
            "password": "clave-de-prueba",
            "csrfmiddlewaretoken": token,
        }
        self.assertRedirects(cliente.post(login, credenciales), reverse("inicio"))

        rechazo = cliente.post(login, credenciales)
        self.assertContains(rechazo, "El formulario de acceso se actualizó.", status_code=403)
        token_nuevo = re.search(
            rb'name="csrfmiddlewaretoken" value="([^"]+)"',
            rechazo.content,
        )[1].decode()
        self.assertRedirects(
            cliente.post(login, {**credenciales, "csrfmiddlewaretoken": token_nuevo}),
            reverse("inicio"),
        )


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class AuditoriaAccesoTests(TestCase):
    # Verifica el escenario: intento fallido registra contexto seguro para usuario conocido.
    def test_intento_fallido_registra_contexto_seguro_para_usuario_conocido(self):
        usuario = get_user_model().objects.create_user(
            username="usuario_auditable", password="clave-correcta",
        )
        perfil = PerfilUsuario.objects.create(usuario=usuario, rut="11.111.111-1")
        self.client.session["flujo"] = "login"
        self.client.session.save()
        clave_sesion = self.client.session.session_key

        respuesta = self.client.post(
            reverse("login"),
            {"rut": perfil.rut, "password": "incorrecta"},
            REMOTE_ADDR="198.51.100.24",
        )

        self.assertEqual(respuesta.status_code, 200)
        evento = BitacoraAuditoria.objects.get(accion="LOGIN_FALLIDO")
        self.assertEqual(evento.usuario_id, usuario.pk)
        contexto = evento.valor_nuevo["contexto"]
        self.assertEqual(contexto["ip"], "198.51.100.24")
        self.assertEqual(len(contexto["identificador_fingerprint"]), 64)
        self.assertNotIn("password", evento.valor_nuevo)
        if "sesion_fingerprint" in contexto:
            self.assertNotEqual(contexto["sesion_fingerprint"], clave_sesion)

    # Verifica el escenario: intento fallido con rut desconocido admite usuario nulo.
    def test_intento_fallido_con_rut_desconocido_admite_usuario_nulo(self):
        respuesta = self.client.post(
            reverse("login"),
            {"rut": "11.111.111-1", "password": "incorrecta"},
        )

        self.assertEqual(respuesta.status_code, 200)
        evento = BitacoraAuditoria.objects.get(accion="LOGIN_FALLIDO")
        self.assertIsNone(evento.usuario_id)
        self.assertEqual(evento.id_registro, 0)
        self.assertTrue(evento.valor_nuevo["contexto"]["identificador_fingerprint"])


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class SalidaTests(TestCase):
    # Verifica el escenario: salida pide confirmacion y cierra sesion por post con csrf.
    def test_salida_pide_confirmacion_y_cierra_sesion_por_post_con_csrf(self):
        usuario = get_user_model().objects.create_user(username="cuenta_de_prueba")
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(usuario)
        inicio = reverse("inicio")
        salida = reverse("logout")

        panel = cliente.get(inicio)
        self.assertContains(panel, "js/navegacion_operativa.js")
        self.assertContains(panel, '<dialog id="confirmacion-salida"')
        self.assertContains(panel, '<dialog id="panel-perfil"')
        self.assertContains(panel, "data-theme-toggle")
        self.assertContains(panel, "data-theme-select")
        self.assertContains(panel, "data-motion-toggle")
        self.assertContains(panel, "data-blur-toggle")
        self.assertContains(panel, "data-abrir-perfil")
        self.assertContains(panel, 'data-confirmar-salida aria-haspopup="dialog"')
        self.assertContains(
            panel,
            '<button type="button" data-cancelar-salida autofocus>Cancelar</button>',
            html=True,
        )
        self.assertContains(panel, f'<form method="post" action="{salida}">')
        self.assertContains(panel, "¿Quieres cerrar sesión?")
        self.assertEqual(cliente.get(salida).status_code, 405)
        self.assertEqual(cliente.post(salida).status_code, 403)

        csrf = cliente.cookies["csrftoken"].value
        self.assertRedirects(
            cliente.post(salida, {"csrfmiddlewaretoken": csrf}),
            reverse("login"),
        )
        self.assertRedirects(cliente.get(inicio), f"{reverse('login')}?next={inicio}")


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class FotoPerfilTests(TestCase):
    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    def setUp(self):
        directorio_media = tempfile.TemporaryDirectory()
        self.addCleanup(directorio_media.cleanup)
        configuracion_media = override_settings(MEDIA_ROOT=directorio_media.name)
        configuracion_media.enable()
        self.addCleanup(configuracion_media.disable)

        self.usuario = get_user_model().objects.create_user(
            username="perfil_foto",
            password="clave-de-prueba",
        )
        self.perfil = PerfilUsuario.objects.create(
            usuario=self.usuario,
            rut="22.222.222-2",
        )
        self.cliente = Client()
        self.cliente.force_login(self.usuario)
        self.url = reverse("perfil_actualizar")

    # Genera una imagen de prueba en memoria para validar la carga de fotos sin archivos personales.
    @staticmethod
    def imagen(formato="JPEG", tamano=(8, 8), **opciones):
        buffer = BytesIO()
        Image.new("RGB", tamano, color=(45, 80, 120)).save(
            buffer,
            format=formato,
            **opciones,
        )
        return buffer.getvalue()

    # Verifica el escenario: subir y eliminar foto de perfil.
    def test_subir_y_eliminar_foto_de_perfil(self):
        respuesta = self.cliente.post(self.url, {
            "foto_perfil": SimpleUploadedFile(
                "perfil.jpg",
                self.imagen(),
                content_type="image/jpeg",
            ),
            "next": "/inicio/",
        })
        self.assertEqual(respuesta.status_code, 302)

        self.perfil.refresh_from_db()
        nombre_archivo = self.perfil.foto_perfil.name
        self.assertTrue(self.perfil.foto_perfil.storage.exists(nombre_archivo))
        panel = self.cliente.get(reverse("inicio"))
        self.assertContains(panel, self.perfil.foto_perfil.url)

        respuesta = self.cliente.post(self.url, {
            "eliminar_foto": "1",
            "next": "/inicio/",
        })
        self.assertEqual(respuesta.status_code, 302)
        self.perfil.refresh_from_db()
        self.assertFalse(self.perfil.foto_perfil)
        self.assertFalse(self.perfil.foto_perfil.storage.exists(nombre_archivo))

    # Verifica el escenario: rechaza extension incompatible y archivo mayor a dos mib.
    def test_rechaza_extension_incompatible_y_archivo_mayor_a_dos_mib(self):
        png = self.imagen("PNG")
        respuesta = self.cliente.post(self.url, {
            "foto_perfil": SimpleUploadedFile(
                "perfil.jpg",
                png,
                content_type="image/jpeg",
            ),
            "next": "/inicio/",
        })
        mensajes = list(get_messages(respuesta.wsgi_request))
        self.assertTrue(any("JPG, PNG o WEBP" in mensaje.message for mensaje in mensajes))

        grande = self.imagen("PNG", tamano=(1200, 1200), compress_level=0)
        self.assertGreater(len(grande), 2 * 1024 * 1024)
        respuesta = self.cliente.post(self.url, {
            "foto_perfil": SimpleUploadedFile(
                "perfil.png",
                grande,
                content_type="image/png",
            ),
            "next": "/inicio/",
        })
        mensajes = list(get_messages(respuesta.wsgi_request))
        self.assertTrue(any("no puede superar 2 MB" in mensaje.message for mensaje in mensajes))

    # Verifica el escenario: actualizacion de foto requiere csrf.
    def test_actualizacion_de_foto_requiere_csrf(self):
        cliente = Client(enforce_csrf_checks=True)
        cliente.force_login(self.usuario)
        self.assertEqual(cliente.post(self.url, {"next": "/inicio/"}).status_code, 403)

        panel = cliente.get(reverse("inicio"))
        token = cliente.cookies["csrftoken"].value
        respuesta = cliente.post(self.url, {
            "csrfmiddlewaretoken": token,
            "foto_perfil": SimpleUploadedFile(
                "perfil.webp",
                self.imagen("WEBP"),
                content_type="image/webp",
            ),
            "next": "/inicio/",
        })
        self.assertEqual(respuesta.status_code, 302)
        self.assertContains(panel, "Perfil y configuración")
