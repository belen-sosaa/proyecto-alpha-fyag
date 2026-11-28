from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from apps.bodega.models import BitacoraAuditoria, PerfilUsuario
from apps.cuentas.roles import ADMIN_TI, BODEGUERO, GERENTE, RRHH


class PanelUsuariosTests(TestCase):
    clave = "Girasoles!48-neblina"

    @classmethod
    def setUpTestData(cls):
        usuario = get_user_model()
        cls.gerente = usuario.objects.create_user(username="gerente")
        cls.gerente.groups.add(Group.objects.create(name=GERENTE))
        cls.ti = usuario.objects.create_user(username="administracion-ti")
        cls.ti.groups.add(Group.objects.create(name=ADMIN_TI))
        cls.cuenta = usuario.objects.create_user(username="op-prueba", password=cls.clave)
        cls.cuenta.groups.add(Group.objects.create(name=BODEGUERO))
        cls.perfil = PerfilUsuario.objects.create(usuario=cls.cuenta, rut="11.111.111-1")

    def setUp(self):
        self.client.force_login(self.gerente)

    def datos_alta(self):
        return {
            "rut": "12.345.678-5", "first_name": "Lucía", "last_name": "Pérez", "rol": BODEGUERO,
            "password1": self.clave, "password2": self.clave,
        }

    def test_solo_gerencia_ve_el_menu_y_puede_acceder_a_las_rutas(self):
        panel = reverse("usuarios")
        empleados = reverse("empleados:empleados")
        inicio = self.client.get(reverse("inicio"))
        self.assertContains(inicio, f'href="{empleados}"', count=1)
        self.assertContains(inicio, f'href="{panel}"', count=1)
        usuarios = self.client.get(panel)
        self.assertContains(usuarios, "Nuevo usuario")
        self.assertEqual(usuarios.context["modulo_actual"]["nombre"], "Usuarios")
        self.assertEqual(Client().get(panel).status_code, 302)
        for cuenta in (self.ti, self.cuenta):
            with self.subTest(cuenta=cuenta):
                cliente = Client()
                cliente.force_login(cuenta)
                self.assertNotContains(cliente.get(reverse("inicio")), f'href="{panel}"')
                self.assertEqual(cliente.get(panel).status_code, 403)
                self.assertEqual(cliente.get(reverse("usuario_detalle", args=[self.cuenta.pk])).status_code, 403)
                self.assertEqual(cliente.post(reverse("usuario_crear"), self.datos_alta()).status_code, 403)
                for accion in ("usuario_bloquear", "usuario_desbloquear"):
                    self.assertEqual(cliente.post(reverse(accion, args=[self.cuenta.pk])).status_code, 403)

    def test_rrhh_puede_ver_empleados_y_no_puede_gestionar_usuarios(self):
        rrhh = get_user_model().objects.create_user(username="rrhh-prueba")
        rrhh.groups.add(Group.objects.create(name=RRHH))
        self.client.force_login(rrhh)
        empleados = self.client.get(reverse("empleados:empleados"))
        self.assertEqual(empleados.status_code, 200)
        self.assertEqual(empleados.context["modulo_actual"]["nombre"], "Empleados")
        self.assertNotContains(empleados, reverse("usuarios"))
        self.assertEqual(self.client.get(reverse("usuarios")).status_code, 403)

    def test_alta_crea_perfil_rol_y_contrasena_y_permite_entrar_por_rut(self):
        respuesta = self.client.post(reverse("usuario_crear"), {**self.datos_alta(), "is_superuser": True})
        cuenta = get_user_model().objects.get(perfilusuario__rut="12345678-5")
        self.assertRedirects(respuesta, reverse("usuario_detalle", args=[cuenta.pk]))
        self.assertTrue(cuenta.check_password(self.clave))
        self.assertFalse(cuenta.is_superuser)
        self.assertEqual(list(cuenta.groups.values_list("name", flat=True)), [BODEGUERO])
        evento = BitacoraAuditoria.objects.get(entidad="Usuario", id_registro=cuenta.pk)
        self.assertEqual(evento.usuario, self.gerente)
        self.assertEqual(evento.valor_nuevo, {"activo": True, "rol": BODEGUERO})
        acceso = Client().post(reverse("login"), {"rut": "12.345.678-5", "password": self.clave})
        self.assertRedirects(acceso, reverse("inicio"))

    def test_rut_repetido_contrasena_invalida_y_rol_falso_no_crean_cuentas(self):
        url = reverse("usuario_crear")
        repetido = self.client.post(url, {**self.datos_alta(), "rut": "11.111.111-1"})
        self.assertContains(repetido, "Ya existe una cuenta con ese RUT.")
        clave_corta = self.client.post(url, {**self.datos_alta(), "password1": "123", "password2": "123"})
        self.assertIn("password2", clave_corta.context["form"].errors)
        rol_falso = self.client.post(url, {**self.datos_alta(), "rol": "superuser"})
        self.assertIn("rol", rol_falso.context["form"].errors)
        self.assertFalse(PerfilUsuario.objects.filter(rut="12345678-5").exists())

    def test_bloqueo_cierra_la_sesion_y_desbloqueo_exige_volver_a_entrar(self):
        sesion_previa = Client()
        sesion_previa.force_login(self.cuenta)
        credenciales = {"rut": self.perfil.rut, "password": self.clave}
        ficha = reverse("usuario_detalle", args=[self.cuenta.pk])
        bloquear = reverse("usuario_bloquear", args=[self.cuenta.pk])
        desbloquear = reverse("usuario_desbloquear", args=[self.cuenta.pk])
        self.assertEqual(self.client.get(bloquear).status_code, 405)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.gerente)
        self.assertEqual(csrf.post(bloquear).status_code, 403)
        for _ in range(2):
            self.assertRedirects(self.client.post(bloquear), ficha)
        self.assertContains(Client().post(reverse("login"), credenciales), "cuenta inactiva")
        self.assertRedirects(self.client.post(desbloquear), ficha)
        self.assertRedirects(sesion_previa.get(reverse("inicio")), "/?next=/inicio/")
        self.assertRedirects(sesion_previa.post(reverse("login"), credenciales), reverse("inicio"))
        self.assertCountEqual(
            BitacoraAuditoria.objects.filter(entidad="Usuario").values_list("accion", flat=True),
            ["BLOQUEAR", "DESBLOQUEAR"],
        )

    def test_desbloqueo_temporal_y_cuentas_protegidas(self):
        self.perfil.intentos_fallidos = 5
        self.perfil.bloqueado_hasta = timezone.now() + timedelta(minutes=15)
        self.perfil.save()
        self.assertContains(self.client.get(reverse("usuarios"), {"q": "11.111.111-1"}), "Bloqueo temporal")
        self.client.post(reverse("usuario_desbloquear", args=[self.cuenta.pk]))
        self.perfil.refresh_from_db()
        self.assertIsNone(self.perfil.bloqueado_hasta)
        self.assertEqual(self.perfil.intentos_fallidos, 0)
        superusuario = get_user_model().objects.create_user(username="soporte-infra", is_superuser=True)
        for cuenta in (self.gerente, superusuario):
            self.assertEqual(self.client.post(reverse("usuario_bloquear", args=[cuenta.pk])).status_code, 403)
            cuenta.refresh_from_db()
            self.assertTrue(cuenta.is_active)

    def test_ficha_muestra_actividad_propia_y_cambios_de_su_cuenta(self):
        for autor, entidad, id_registro, detalle in (
            (self.cuenta, "Despacho", 10, "Salida de prueba"),
            (self.gerente, "Usuario", self.cuenta.pk, "Cambio en esta cuenta"),
            (self.ti, "Usuario", self.ti.pk, "Cambio de otra cuenta"),
        ):
            BitacoraAuditoria.objects.create(usuario=autor, accion="CREAR", entidad=entidad, id_registro=id_registro, detalle=detalle)
        ficha = self.client.get(reverse("usuario_detalle", args=[self.cuenta.pk]))
        self.assertContains(ficha, "Salida de prueba")
        self.assertContains(ficha, "Cambio en esta cuenta")
        self.assertNotContains(ficha, "Cambio de otra cuenta")
        self.assertContains(ficha, "Último inicio de sesión")
        self.assertEqual(ficha.context["pagina"][0].detalle, "Cambio en esta cuenta")
