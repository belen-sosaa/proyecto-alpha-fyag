from io import BytesIO
import re
import tempfile

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from PIL import Image

from apps.bodega.models import PerfilUsuario


class AccesoCsrfTests(TestCase):
    def test_formulario_desactualizado_permite_reintentar_con_un_token_valido(self):
        usuario = get_user_model().objects.create_user(username="seguridad_login", password="clave-de-prueba")
        perfil = PerfilUsuario.objects.create(usuario=usuario, rut="11.111.111-1")
        cliente = Client(enforce_csrf_checks=True)
        login = reverse("login")
        formulario = cliente.get(login)
        token = re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"', formulario.content)[1].decode()
        credenciales = {"rut": perfil.rut, "password": "clave-de-prueba", "csrfmiddlewaretoken": token}
        self.assertRedirects(cliente.post(login, credenciales), reverse("inicio"))

        rechazo = cliente.post(login, credenciales)
        self.assertContains(rechazo, "El formulario de acceso se actualizó.", status_code=403)
        token_nuevo = re.search(rb'name="csrfmiddlewaretoken" value="([^"]+)"', rechazo.content)[1].decode()
        self.assertRedirects(cliente.post(login, {**credenciales, "csrfmiddlewaretoken": token_nuevo}), reverse("inicio"))


class SalidaTests(TestCase):
    # Se activa la validación CSRF para comprobar que solo la confirmación puede cerrar la sesión.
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
        self.assertContains(panel, '<button type="button" data-cancelar-salida autofocus>Cancelar</button>', html=True)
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


class FotoPerfilTests(TestCase):
    def setUp(self):
        self.directorio_media = tempfile.TemporaryDirectory()
        self.addCleanup(self.directorio_media.cleanup)
        configuracion_media = override_settings(MEDIA_ROOT=self.directorio_media.name)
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

    @staticmethod
    def imagen(formato="JPEG", tamano=(8, 8), **opciones):
        buffer = BytesIO()
        Image.new("RGB", tamano, color=(45, 80, 120)).save(
            buffer,
            format=formato,
            **opciones,
        )
        return buffer.getvalue()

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

    def test_rechaza_extension_incompatible_y_archivo_mayor_a_dos_mib(self):
        png = self.imagen("PNG")
        archivo_extension_incorrecta = SimpleUploadedFile(
            "perfil.jpg",
            png,
            content_type="image/jpeg",
        )
        respuesta = self.cliente.post(self.url, {
            "foto_perfil": archivo_extension_incorrecta,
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
