from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Group
from django.contrib.staticfiles import finders
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponse
from django.test import RequestFactory, TestCase
from django.urls import reverse

from apps.compras.models import EntidadComercial, FacturaCompra
from apps.empleados.decorators import facultad_requerida, roles_validos
from apps.empleados.models import PerfilUsuario
from apps.despachos.models import Despacho
from .models import (
    Articulo,
    BitacoraAuditoria,
    Categoria,
    ConteoInventario,
    DetalleConteoInventario,
    MovimientoCardex,
    Obra,
)
from apps.empleados.roles import (
    ADMIN_BODEGA,
    ADMIN_TI,
    AUDITOR,
    BODEGUERO,
    FINANZAS,
    FACULTADES,
    GERENTE,
    RRHH,
    SIN_ROL,
    SUPERVISOR,
    TECNICO,
    claves_de,
    permisos_de,
    puede,
    rol_principal,
)


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class RolesTests(TestCase):
    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    @classmethod
    def setUpTestData(cls):
        cls.usuarios = {}
        for rol in (
            GERENTE, ADMIN_TI, ADMIN_BODEGA, BODEGUERO, FINANZAS,
            SUPERVISOR, TECNICO, AUDITOR, RRHH,
        ):
            grupo = Group.objects.create(name=rol)
            usuario = get_user_model().objects.create_user(username=f"usuario_{grupo.pk}")
            usuario.groups.add(grupo)
            cls.usuarios[rol] = usuario

    # Verifica el escenario: reconoce los roles operativos.
    def test_reconoce_los_roles_operativos(self):
        self.assertCountEqual(roles_validos(), self.usuarios)
        for rol, usuario in self.usuarios.items():
            with self.subTest(rol=rol):
                self.assertEqual(rol_principal(usuario), rol)

    # Verifica el escenario: finanzas y gerente pueden emitir orden de compra.
    def test_finanzas_y_gerente_pueden_emitir_orden_de_compra(self):
        for rol, usuario in self.usuarios.items():
            with self.subTest(rol=rol):
                self.assertEqual(puede(usuario, "emitir_oc"), rol in (FINANZAS, GERENTE))

    # Verifica el escenario: ti y gerente pueden gestionar usuarios.
    def test_ti_y_gerente_pueden_gestionar_usuarios(self):
        for rol, usuario in self.usuarios.items():
            with self.subTest(rol=rol):
                self.assertEqual(puede(usuario, "gestionar_usuarios"), rol in (ADMIN_TI, GERENTE))
        self.assertEqual(claves_de(self.usuarios[ADMIN_TI]), ("panel", "usuarios"))

    # Verifica el escenario: gerente tiene todas las facultades excepto solicitar reposicion.
    def test_gerente_tiene_todas_las_facultades_excepto_solicitar_reposicion(self):
        gerente = self.usuarios[GERENTE]
        gerente.groups.add(self.usuarios[RRHH].groups.get())
        self.assertEqual(rol_principal(gerente), GERENTE)
        for facultad in FACULTADES:
            with self.subTest(facultad=facultad):
                self.assertEqual(
                    puede(gerente, facultad),
                    facultad != "solicitar_reposicion",
                )
        self.assertFalse(puede(gerente, "facultad_inexistente"))
        self.client.force_login(gerente)
        for ruta in (
            "inicio", "bodega_web", "catalogo_listar", "despachos", "obras",
            "auditoria", "compras", "finanzas", "entidades",
            "empleados:empleados", "empleados:crear", "reportes:ingresos",
            "reportes:egresos", "reportes:inventario", "reportes:cardex",
        ):
            with self.subTest(ruta=ruta):
                self.assertEqual(self.client.get(reverse(ruta)).status_code, 200)
        self.assertEqual(self.client.get(reverse("cardex")).status_code, 200)

    # Verifica el escenario: bodeguero puede crear presupuesto desde compras.
    def test_bodeguero_puede_crear_presupuesto_desde_compras(self):
        usuario = self.usuarios[BODEGUERO]
        self.assertIn("compras", claves_de(usuario))
        self.assertTrue(permisos_de(usuario)["crear_presupuesto"])

    # Verifica el escenario: grupo desconocido no concede facultades.
    def test_grupo_desconocido_no_concede_facultades(self):
        usuario = get_user_model().objects.create_user(username="usuario_legado")
        usuario.groups.add(Group.objects.create(name="Admin"))
        self.assertEqual(rol_principal(usuario), SIN_ROL)
        self.assertFalse(puede(usuario, "ingresar_articulo"))

    # Verifica el escenario: decorador exige autenticacion y facultad.
    def test_decorador_exige_autenticacion_y_facultad(self):
        # Prepara una solicitud de despacho de prueba para comparar la respuesta entre roles.
        @facultad_requerida("emitir_oc")
        def emitir(request):
            return HttpResponse()

        solicitud = RequestFactory().post("/compras/1/oc/")
        solicitud.user = AnonymousUser()
        self.assertEqual(emitir(solicitud).status_code, 302)

        solicitud.user = self.usuarios[BODEGUERO]
        with self.assertRaises(PermissionDenied):
            emitir(solicitud)

        solicitud.user = self.usuarios[FINANZAS]
        self.assertEqual(emitir(solicitud).status_code, 200)

    # Verifica el escenario: formulario actual conserva sus roles autorizados.
    def test_formulario_actual_conserva_sus_roles_autorizados(self):
        url = reverse("articulo_crear")
        self.client.force_login(self.usuarios[ADMIN_TI])
        self.assertEqual(self.client.get(url).status_code, 403)

        self.client.force_login(self.usuarios[ADMIN_BODEGA])
        self.assertEqual(self.client.get(url).status_code, 200)

        grupo = Group.objects.create(name="Administrador General")
        usuario = get_user_model().objects.create_user(username="administrador_actual")
        usuario.groups.add(grupo)
        self.client.force_login(usuario)
        self.assertEqual(self.client.get(url).status_code, 200)

    # Verifica el escenario: supervisor solo ve recepcion en bodega y despachos.
    def test_supervisor_solo_ve_recepcion_en_bodega_y_despachos(self):
        self.client.force_login(self.usuarios[SUPERVISOR])
        for ruta in ("bodega_web", "despachos"):
            with self.subTest(ruta=ruta):
                respuesta = self.client.get(reverse(ruta))
                self.assertContains(respuesta, "Recepción de despachos")
                self.assertNotContains(respuesta, f'href="{reverse("finanzas")}"')
                self.assertNotContains(respuesta, f'href="{reverse("catalogo_listar")}"')
                self.assertNotContains(respuesta, reverse("procesar_despacho"))

    # Verifica el escenario: ti no recibe modulos operativos y finanzas ve su modulo.
    def test_ti_no_recibe_modulos_operativos_y_finanzas_ve_su_modulo(self):
        for rol in (ADMIN_TI, FINANZAS):
            with self.subTest(rol=rol):
                self.client.force_login(self.usuarios[rol])
                respuesta = self.client.get(reverse("bodega_web"))
                if rol == ADMIN_TI:
                    self.assertNotContains(respuesta, 'id="existencias"')
                self.assertNotContains(respuesta, 'href="' + reverse("articulo_crear") + '"')
                if rol == FINANZAS:
                    self.assertContains(respuesta, f'href="{reverse("finanzas")}"')
                    self.assertContains(respuesta, f'href="{reverse("compras")}"')
                    self.assertNotContains(self.client.get(reverse("finanzas")), f'href="{reverse("compras")}"')
                    self.assertContains(respuesta, "Entradas de materiales")
                else:
                    self.assertNotContains(respuesta, f'href="{reverse("finanzas")}"')
                    self.assertNotContains(respuesta, f'href="{reverse("catalogo_listar")}"')

    # Verifica el escenario: modulos operativos separan inventario auditoria y facturas.
    def test_modulos_operativos_separan_inventario_auditoria_y_facturas(self):
        usuario = self.usuarios[ADMIN_BODEGA]
        self.client.force_login(usuario)
        proveedor = EntidadComercial.objects.create(rut="11111111-1", razon_social="Proveedor de prueba")
        FacturaCompra.objects.create(
            proveedor=proveedor, folio="QA-01", fecha_emision="2026-11-21", usuario_registro=usuario,
            subtotal_neto=100, iva=19, total=119,
        )
        BitacoraAuditoria.objects.create(
            usuario=usuario, accion="CREAR", entidad="Articulo", id_registro=1, detalle="Evento de prueba",
        )

        bodega = self.client.get(reverse("bodega_web"))
        for ruta in ("bodega_web", "despachos", "catalogo_listar", "finanzas", "compras"):
            self.assertContains(bodega, f'href="{reverse(ruta)}"')
        self.assertContains(bodega, "Ajuste de stock")
        self.assertContains(bodega, f'href="{reverse("ajuste_crear")}"')
        self.assertContains(bodega, "Entradas de materiales")
        self.assertContains(bodega, f'href="{reverse("compras")}"')
        self.assertNotContains(bodega, "Evento de prueba")
        self.assertContains(self.client.get(reverse("auditoria")), "Evento de prueba")
        self.assertContains(self.client.get(reverse("compras")), "Factura QA-01")
        from django.utils import formats
        total_esperado = formats.number_format(119, decimal_pos=2)
        self.assertContains(self.client.get(reverse("finanzas")), total_esperado)

        self.client.force_login(self.usuarios[BODEGUERO])
        dashboard_bodeguero = self.client.get(reverse("bodega_web"))
        self.assertContains(dashboard_bodeguero, "Entradas de materiales")
        self.assertNotContains(dashboard_bodeguero, f'href="{reverse("ajuste_crear")}"')
        self.assertEqual(self.client.get(reverse("auditoria")).status_code, 403)
        self.assertEqual(self.client.get(reverse("finanzas")).status_code, 403)
        compras = self.client.get(reverse("compras"))
        self.assertContains(compras, "Factura QA-01")
        self.assertNotContains(compras, total_esperado)

    # Verifica el escenario: roles ajenos a bodega no pueden despachar ni buscar obras.
    def test_roles_ajenos_a_bodega_no_pueden_despachar_ni_buscar_obras(self):
        for rol in (ADMIN_TI, SUPERVISOR, FINANZAS, AUDITOR, RRHH):
            with self.subTest(rol=rol):
                self.client.force_login(self.usuarios[rol])
                self.assertEqual(self.client.post(reverse("procesar_despacho")).status_code, 403)
                self.assertEqual(self.client.get(reverse("obras_buscar"), {"q": "Edi"}).status_code, 403)

    # Verifica el escenario: cardex muestra valores de auditoria y protege costos.
    def test_cardex_muestra_valores_de_auditoria_y_protege_costos(self):
        categoria = Categoria.objects.create(nombre="Cardex")
        articulo = Articulo.objects.create(
            sku="CARD-TEST", descripcion="Insumo de prueba", categoria=categoria,
            stock_fisico=1,
        )
        MovimientoCardex.objects.create(
            tipo=MovimientoCardex.Tipo.AJUSTE, cantidad=1, articulo=articulo,
            usuario=self.usuarios[ADMIN_BODEGA], stock_resultante=1,
            documento_referencia="MOVIMIENTO-CARDEX",
        )
        BitacoraAuditoria.objects.create(
            usuario=self.usuarios[ADMIN_BODEGA], accion="EDITAR", entidad="Articulo", id_registro=1,
            valor_anterior={"stock_fisico": 10}, valor_nuevo={"stock_fisico": 8},
            detalle="SOLO-AUDITORIA",
        )
        BitacoraAuditoria.objects.create(
            usuario=self.usuarios[FINANZAS], accion="COMPRA", entidad="FacturaCompra", id_registro=1,
            valor_nuevo={"subtotal_neto": "999.12"},
        )
        url = reverse("cardex")
        destino = reverse("reportes:cardex")
        self.client.force_login(self.usuarios[AUDITOR])
        respuesta = self.client.get(url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.wsgi_request.resolver_match.func.__name__, "reporte_cardex")
        self.assertContains(respuesta, "MOVIMIENTO-CARDEX")
        self.assertNotContains(respuesta, "SOLO-AUDITORIA")
        self.assertEqual(self.client.get(destino).status_code, 200)
        self.client.force_login(self.usuarios[FINANZAS])
        self.assertEqual(self.client.get(destino).status_code, 200)
        self.client.force_login(self.usuarios[BODEGUERO])
        self.assertEqual(self.client.get(destino).status_code, 403)

    # Verifica el escenario: bodega y catalogo distinguen stock minimo y critico.
    def test_bodega_y_catalogo_distinguen_stock_minimo_y_critico(self):
        self.client.force_login(self.usuarios[ADMIN_BODEGA])
        categoria = Categoria.objects.create(nombre="Insumos")
        articulo = Articulo.objects.create(
            sku="QA-STOCK", descripcion="Filtro", categoria=categoria,
            stock_minimo=8, stock_critico=4, stock_fisico=9,
        )
        estados = (
            (9, "Stock Normal", ""),
            (8, "Stock Bajo", " estado-stock-bajo"),
            (5, "Stock Bajo", " estado-stock-bajo"),
            (4, "Stock Crítico", " estado-stock-critico"),
        )
        for saldo, estado, clase_catalogo in estados:
            with self.subTest(saldo=saldo):
                articulo.stock_fisico = saldo
                articulo.save(update_fields=["stock_fisico"])
                articulo.refresh_from_db()
                self.assertEqual(articulo.estado_registrado, estado)
                texto = f"{estado} · Reponer" if estado == "Stock Bajo" else estado
                self.assertContains(
                    self.client.get(reverse("bodega_web")),
                    f'<span class="estado-stock{clase_catalogo}">{texto}</span>', html=True,
                )
                self.assertContains(
                    self.client.get(reverse("catalogo_listar")),
                    f'<span class="estado-stock{clase_catalogo}">{texto}</span>', html=True,
                )

    # Verifica el escenario: bodega integra catalogo filtrable y muestra actividad reciente.
    def test_bodega_integra_catalogo_filtrable_y_muestra_actividad_reciente(self):
        usuario = self.usuarios[ADMIN_BODEGA]
        self.client.force_login(usuario)
        url = reverse("bodega_web")

        respuesta_vacia = self.client.get(url)
        self.assertContains(respuesta_vacia, "Sin despachos recientes.")
        self.assertContains(respuesta_vacia, "Sin mermas ni devoluciones recientes.")
        self.assertContains(respuesta_vacia, "Sin conteos registrados.")

        categoria = Categoria.objects.create(nombre="Insumos de prueba")
        articulo = Articulo.objects.create(
            sku="QA-RECENTE", descripcion="Filtro reciente", categoria=categoria, stock_fisico=8,
        )
        otra_categoria = Categoria.objects.create(nombre="Otros insumos")
        otro_articulo = Articulo.objects.create(
            sku="QA-OTRO", descripcion="Insumo alternativo", categoria=otra_categoria, stock_fisico=3,
        )
        obra = Obra.objects.create(nombre="Obra reciente")
        Despacho.objects.create(
            articulo=articulo, obra=obra, cantidad=2, usuario=usuario,
        )
        MovimientoCardex.objects.create(
            tipo=MovimientoCardex.Tipo.MERMA,
            cantidad=1,
            articulo=articulo,
            usuario=usuario,
            stock_resultante=7,
            justificacion="Daño durante revisión",
        )
        conteo = ConteoInventario.objects.create(usuario=usuario)
        DetalleConteoInventario.objects.create(
            conteo=conteo, articulo=articulo, stock_sistema=8, stock_fisico=8,
        )

        respuesta = self.client.get(url)
        contenido = respuesta.content.decode()
        self.assertContains(respuesta, 'aria-label="Tabla de insumos"')
        self.assertIn("Filtro reciente a Obra reciente", contenido)
        self.assertIn("Merma · Filtro reciente", contenido)
        self.assertIn("Finalizado · 1 insumo", contenido)
        self.assertContains(respuesta, f'href="{reverse("catalogo_listar")}"')
        self.assertNotContains(respuesta, "Nuevo despacho")
        self.assertNotContains(respuesta, f'href="{reverse("articulo_crear")}"')

        resultado_busqueda = self.client.get(url, {"q": "Filtro"})
        self.assertContains(resultado_busqueda, "QA-RECENTE")
        self.assertNotContains(resultado_busqueda, "QA-OTRO")
        resultado_categoria = self.client.get(url, {"categoria": otra_categoria.pk})
        self.assertContains(resultado_categoria, "QA-OTRO")
        self.assertNotContains(resultado_categoria, "QA-RECENTE")

        self.client.force_login(self.usuarios[BODEGUERO])
        respuesta_bodeguero = self.client.get(url)
        self.assertNotContains(respuesta_bodeguero, "Obra reciente")
        self.assertNotContains(respuesta_bodeguero, "Último movimiento")

    # Verifica el escenario: bodega pagina el listado completo de insumos.
    def test_bodega_pagina_el_listado_completo_de_insumos(self):
        self.client.force_login(self.usuarios[ADMIN_BODEGA])
        categoria = Categoria.objects.create(nombre="Paginación")
        for indice in range(26):
            Articulo.objects.create(
                sku=f"PG-{indice:03}",
                descripcion=f"Insumo {indice}",
                categoria=categoria,
            )

        primera_pagina = self.client.get(reverse("bodega_web"))
        self.assertContains(primera_pagina, "PG-000")
        self.assertNotContains(primera_pagina, "PG-025")
        segunda_pagina = self.client.get(reverse("bodega_web"), {"pagina": 2})
        self.assertContains(segunda_pagina, "PG-025")
        self.assertContains(segunda_pagina, "Página 2 de 2")

    # Verifica el escenario: bodega puede despachar y descontar stock.
    def test_bodega_puede_despachar_y_descontar_stock(self):
        self.assertIsNotNone(finders.find("js/obra_auto.js"))
        obra = Obra.objects.create(nombre="Edificio A")
        categoria = Categoria.objects.create(nombre="Herramientas")
        for rol in (BODEGUERO, ADMIN_BODEGA):
            with self.subTest(rol=rol):
                articulo = Articulo.objects.create(
                    sku=rol, descripcion="Insumo de prueba", categoria=categoria,
                    stock_fisico=10, precio_lista=125,
                )
                usuario = self.usuarios[rol]
                self.client.force_login(usuario)
                pagina = self.client.get(reverse("despachos"))
                self.assertContains(pagina, 'action="' + reverse("procesar_despacho") + '"')
                self.assertContains(pagina, "js/obra_auto.js")
                self.assertEqual(self.client.get(reverse("obras_buscar"), {"q": "Ed"}).json(), [])
                self.assertEqual(
                    self.client.get(reverse("obras_buscar"), {"q": "Edi"}).json(),
                    [{"id": obra.pk, "nombre": obra.nombre}],
                )

                respuesta = self.client.post(reverse("procesar_despacho"), {
                    "articulo": articulo.pk,
                    "obra": obra.pk,
                    "cantidad": 3,
                    "receptor_asignado": self.usuarios[SUPERVISOR].pk,
                })

                self.assertRedirects(respuesta, reverse("despachos"))
                articulo.refresh_from_db()
                self.assertEqual(articulo.stock_fisico, 10)
                despacho = Despacho.objects.get(articulo=articulo, usuario=usuario, cantidad=3)
                self.assertEqual(despacho.estado, Despacho.Estado.PENDIENTE_FIRMA)
                self.assertEqual(despacho.receptor_asignado, self.usuarios[SUPERVISOR])
                self.assertTrue(despacho.detalles.filter(articulo=articulo, cantidad=3).exists())
                self.assertFalse(MovimientoCardex.objects.filter(articulo=articulo).exists())


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class AccesoRUTTests(TestCase):
    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    @classmethod
    def setUpTestData(cls):
        cls.usuario = get_user_model().objects.create_user(
            username="cuenta_bodega", first_name="Camila", last_name="Fuentes", password="clave-de-test"
        )
        cls.usuario.groups.add(Group.objects.create(name=ADMIN_BODEGA))
        PerfilUsuario.objects.create(usuario=cls.usuario, rut="11.111.111-1")

    # Verifica el escenario: login por rut muestra nombre y rol en web.
    def test_login_por_rut_muestra_nombre_y_rol_en_web(self):
        respuesta = self.client.post(reverse("login"), {
            "rut": "11.111.111-1", "password": "clave-de-test",
        }, follow=True)
        self.assertRedirects(respuesta, reverse("inicio"))
        self.assertContains(respuesta, "Camila Fuentes")
        self.assertContains(respuesta, ADMIN_BODEGA)
        self.assertNotContains(respuesta, "Usuario de Sistema")
        self.assertEqual(self.client.get(reverse("articulo_crear")).status_code, 200)

    # Verifica el escenario: login por rut sin puntos abre inicio para bodega y supervision.
    def test_login_por_rut_sin_puntos_abre_inicio_para_bodega_y_supervision(self):
        for rol in (BODEGUERO, SUPERVISOR):
            with self.subTest(rol=rol):
                self.usuario.groups.set([Group.objects.create(name=rol)])
                respuesta = self.client.post(reverse("login"), {
                    "rut": "11111111-1", "password": "clave-de-test",
                }, follow=True)
                self.assertRedirects(respuesta, reverse("inicio"))
                self.assertContains(respuesta, "Camila Fuentes")
                self.assertContains(respuesta, rol)
                self.client.logout()

    # Verifica el escenario: login no pide elegir version.
    def test_login_no_pide_elegir_version(self):
        respuesta = self.client.get(reverse("login"))
        self.assertContains(respuesta, 'name="rut"')
        self.assertContains(respuesta, "js/formato_rut.js")
        self.assertIsNotNone(finders.find("js/formato_rut.js"))
        self.assertNotContains(respuesta, 'name="destino"')
        self.assertEqual(self.client.get("/static/js/formato_rut.js").status_code, 200)
        self.assertEqual(self.client.get("/static/images/logo_fyag.png").status_code, 200)

    # Verifica el escenario: login respeta el destino original del enlace.
    def test_login_respeta_el_destino_original_del_enlace(self):
        url = reverse("articulo_crear")
        respuesta = self.client.post(reverse("login"), {
            "rut": "11.111.111-1", "password": "clave-de-test", "next": url,
        })
        self.assertRedirects(respuesta, url)

    # Verifica el escenario: acceso por rut respeta los permisos de ti.
    def test_acceso_por_rut_respeta_los_permisos_de_ti(self):
        usuario = get_user_model().objects.create_user(username="cuenta_ti", password="clave-de-test")
        usuario.groups.add(Group.objects.create(name=ADMIN_TI))
        PerfilUsuario.objects.create(usuario=usuario, rut="22.222.222-2")

        respuesta = self.client.post(reverse("login"), {
            "rut": "22.222.222-2", "password": "clave-de-test",
        }, follow=True)
        self.assertRedirects(respuesta, reverse("inicio"))
        self.assertContains(respuesta, "cuenta_ti")
        self.assertContains(respuesta, ADMIN_TI)
        self.assertEqual(self.client.get(reverse("articulo_crear")).status_code, 403)

    # Verifica el escenario: login rechaza nombre de usuario rut incorrecto y clave erronea.
    def test_login_rechaza_nombre_de_usuario_rut_incorrecto_y_clave_erronea(self):
        for rut, password in (
            ("cuenta_bodega", "clave-de-test"),
            ("11.111.111-2", "clave-de-test"),
            ("22.222.222-2", "clave-de-test"),
            ("11.111.111-1", "clave-incorrecta"),
        ):
            with self.subTest(rut=rut):
                respuesta = self.client.post(reverse("login"), {"rut": rut, "password": password})
                self.assertContains(respuesta, "RUT o contraseña incorrectos")
                self.assertNotIn("_auth_user_id", self.client.session)

    # Verifica el escenario: login rechaza cuentas inactivas.
    def test_login_rechaza_cuentas_inactivas(self):
        self.usuario.is_active = False
        self.usuario.save(update_fields=["is_active"])
        respuesta = self.client.post(reverse("login"), {
            "rut": "11.111.111-1", "password": "clave-de-test",
        })
        self.assertContains(respuesta, "RUT o contraseña incorrectos")
        self.assertNotIn("_auth_user_id", self.client.session)

    # Verifica el escenario: rut es unico independientemente del formato.
    def test_rut_es_unico_independientemente_del_formato(self):
        otro = get_user_model().objects.create_user(username="otro_usuario")
        duplicado = PerfilUsuario(usuario=otro, rut="11111111-1")
        with self.assertRaisesMessage(ValidationError, "RUT"):
            duplicado.full_clean()

    # Verifica el escenario: formatos del rut comparten el bloqueo y su vencimiento.
    def test_formatos_del_rut_comparten_el_bloqueo_y_su_vencimiento(self):
        url = reverse("login")
        inicio = datetime(2026, 11, 19, 15, tzinfo=timezone.utc)
        perfil = self.usuario.perfilusuario
        with patch("apps.empleados.forms.timezone.now", return_value=inicio) as reloj:
            for rut in ("11.111.111-1", "11111111-1", "111111111", "11.111.111-1", "11111111-1"):
                self.client.post(url, {"rut": rut, "password": "clave-incorrecta"})

            perfil.refresh_from_db()
            vence = inicio + timedelta(minutes=15)
            self.assertEqual(perfil.intentos_fallidos, 5)
            self.assertEqual(perfil.bloqueado_hasta, vence)

            credenciales = {"rut": "111111111", "password": "clave-de-test"}
            reloj.return_value = vence - timedelta(seconds=1)
            self.assertContains(self.client.post(url, credenciales), "RUT o contraseña incorrectos")
            perfil.refresh_from_db()
            self.assertEqual(perfil.bloqueado_hasta, vence)

            reloj.return_value = vence
            self.assertRedirects(self.client.post(url, credenciales), reverse("inicio"))

        perfil.refresh_from_db()
        self.assertEqual(perfil.intentos_fallidos, 0)
        self.assertIsNone(perfil.bloqueado_hasta)
