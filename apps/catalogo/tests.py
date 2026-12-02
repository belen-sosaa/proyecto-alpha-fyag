import re
from unittest.mock import patch

from django.contrib.auth.models import Group, Permission, User
from django.test import TestCase
from django.urls import reverse
from pymongo.errors import ServerSelectionTimeoutError

from apps.bodega.models import (
    Articulo,
    BitacoraAuditoria,
    Categoria,
    MovimientoCardex,
    Obra,
)
from apps.despachos.models import Despacho

# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class CatalogoInsumosCRUDTests(TestCase):
    # Suite de pruebas unitarias e integrales para el Catálogo de Insumos:
    # 1. Seguridad RBAC (Principio de Mínimo Privilegio).
    # 2. CREATE: Creación de insumos, unicidad (SKU/Barra) y huella en Bitácora.
    # 3. READ: Listado, búsqueda multicriterio y filtrado por categoría.
    # 4. UPDATE: Edición con captura de estado anterior y nuevo en Bitácora.
    # 5. DELETE: Bloqueo de eliminación física ante despachos o stock existente.

    def setUp(self):
        # PREPARACIÓN DEL ENTORNO DE PRUEBAS (Fixture inicial):
        # Se ejecuta automáticamente antes de cada prueba para aislar los datos.
        # --- A. Datos maestros de apoyo (Categorías y Obra destino) ---
        self.cat_refrigeracion = Categoria.objects.create(nombre="Refrigeración")
        self.cat_electricidad = Categoria.objects.create(nombre="Electricidad")

        self.obra = Obra.objects.create(
            nombre="Planta Agroindustrial Chillán",
            latitud=-36.606,
            longitud=-72.103,
        )

        # --- B. Configuración de Usuarios y Roles (Matriz RBAC) ---
        # Rol 1: Supervisor de Obra -> Limitado al módulo de despacho;
        # NO posee permisos para acceder al catálogo de insumos.
        self.supervisor = User.objects.create_user(
            username="supervisor",
            password="PasswordSegura123!",
        )
        self.supervisor.groups.add(Group.objects.create(name="Supervisor de Obra"))

        # Rol 2: Bodeguero -> Permiso exclusivo de lectura (view_articulo)
        # para consultar existencias y ubicaciones sin alterar el catálogo.
        self.bodeguero = User.objects.create_user(
            username="bodeguero",
            password="PasswordSegura123!",
        )
        self.bodeguero.groups.add(Group.objects.create(name="Bodeguero"))
        perm_ver = Permission.objects.get(codename="view_articulo")
        self.bodeguero.user_permissions.add(perm_ver)

        # Rol 3: Administrador de Bodega -> Permisos completos para el CRUD
        # (Listar, Crear, Editar y Eliminar insumos sin movimientos).
        self.admin_bodega = User.objects.create_user(
            username="admin_bodega",
            password="PasswordSegura123!",
        )
        self.admin_bodega.groups.add(Group.objects.create(name="Administrador de Bodega"))
        permisos_crud = Permission.objects.filter(
            codename__in=[
                "view_articulo",    #Read (Leer)
                "add_articulo",     #Create (Crear)
                "change_articulo",  #Update (Actualizar)
                "delete_articulo",  #Delete (Eliminar)
            ]
        )
        self.admin_bodega.user_permissions.set(permisos_crud)

        # --- C. Insumos de prueba en distintos estados operativos ---
        # Insumo 1: Sin existencias (stock 0) y sin despachos (apto para borrado)
        self.insumo_sin_movimientos = Articulo.objects.create(
            sku="REF-001",
            codigo_barras="780000000001",
            descripcion="Gas Refrigerante R410A",
            categoria=self.cat_refrigeracion,
            unidad_medida="cilindro",
            ubicacion_fisica="Pasillo A-1",
            stock_fisico=0,
            stock_minimo=10,
            stock_critico=5,
        )

        # Insumo 2: Con existencias físicas en bodega (bloqueado para borrado)
        self.insumo_con_stock = Articulo.objects.create(
            sku="ELE-002",
            codigo_barras="780000000002",
            descripcion="Contactor Trifásico 220V",
            categoria=self.cat_electricidad,
            unidad_medida="unidad",
            ubicacion_fisica="Estante B-4",
            stock_fisico=15,
            stock_minimo=5,
            stock_critico=2,
        )

    # ==========================================================================
    # SECCIÓN 1: PRUEBAS DE SEGURIDAD Y PERMISOS POR ROL (RBAC)
    # ==========================================================================

    def test_rbac_supervisor_bloqueado_en_catalogo(self):
        # Verifica que el Supervisor de Obra (restringido al módulo de despacho)
        # reciba respuesta HTTP 403 (Prohibido) en todas las rutas del CRUD.
        # 1. Preparar: Iniciar sesión como Supervisor de Obra
        self.client.login(username="supervisor", password="PasswordSegura123!")

        # 2. Ejecutar: Intentar acceder a las 4 vistas del CRUD del catálogo
        resp_listar = self.client.get(reverse("catalogo_listar"))
        resp_crear = self.client.get(reverse("catalogo_crear"))
        resp_editar = self.client.get(
            reverse("catalogo_editar", args=[self.insumo_sin_movimientos.pk])
        )
        resp_eliminar = self.client.get(
            reverse("catalogo_eliminar", args=[self.insumo_sin_movimientos.pk])
        )

        # 3. Verificar: El backend bloquea todas las solicitudes con código 403
        self.assertEqual(resp_listar.status_code, 403)
        self.assertEqual(resp_crear.status_code, 403)
        self.assertEqual(resp_editar.status_code, 403)
        self.assertEqual(resp_eliminar.status_code, 403)

    def test_rbac_bodeguero_solo_lectura_en_catalogo(self):
        # Verifica que el Bodeguero pueda consultar el catálogo (HTTP 200),
        # pero sea bloqueado al intentar crear o eliminar insumos (HTTP 403).
        # 1. Preparar: Iniciar sesión como Bodeguero
        self.client.login(username="bodeguero", password="PasswordSegura123!")

        # 2. Ejecutar: Consultar listado e intentar mutaciones (POST)
        resp_listar = self.client.get(reverse("catalogo_listar"))
        resp_crear = self.client.post(reverse("catalogo_crear"), {})
        resp_eliminar = self.client.post(
            reverse("catalogo_eliminar", args=[self.insumo_sin_movimientos.pk])
        )

        # 3. Verificar: Lectura permitida (200) y escritura denegada (403)
        self.assertEqual(resp_listar.status_code, 200)
        self.assertContains(resp_listar, 'id="menu-operativo"')
        self.assertContains(resp_listar, f'href="{reverse("bodega_web")}">Volver a Bodega</a>')
        detalle = self.client.get(reverse("articulo_detalle", args=[self.insumo_sin_movimientos.pk]))
        menu_pattern = re.compile(r'<nav class="modulos-operativos".*?</nav>', re.DOTALL)
        for respuesta in (resp_listar, detalle):
            menu = menu_pattern.search(respuesta.content.decode())
            self.assertIsNotNone(menu)
            self.assertNotIn(f'href="{reverse("catalogo_listar")}"', menu.group(0))
            self.assertIn(f'href="{reverse("bodega_web")}"', menu.group(0))
        self.assertEqual(resp_crear.status_code, 403)
        self.assertEqual(resp_eliminar.status_code, 403)

    # ==========================================================================
    # SECCIÓN 2: CREATE (CREAR INSUMO, UNICIDAD Y BITÁCORA DE AUDITORÍA)
    # ==========================================================================

    def test_crear_insumo_exitoso_y_auditoria(self):
        # Verifica que un Administrador de Bodega pueda crear un insumo nuevo
        # y que se genere automáticamente el registro en BitacoraAuditoria.
        # 1. Preparar: Iniciar sesión como Administrador y armar datos del formulario
        self.client.login(username="admin_bodega", password="PasswordSegura123!")
        datos_nuevos = {
            "sku": "REF-999",
            "codigo_barras": "780999999999",
            "descripcion": "Compresor Danfoss 3HP",
            "categoria": self.cat_refrigeracion.pk,
            "unidad_medida": "unidad",
            "ubicacion_fisica": "Bodega Central P2",
            "stock_minimo": 4,
            "stock_critico": 2,
        }

        # 2. Ejecutar: Enviar petición POST a la vista de creación
        respuesta = self.client.post(reverse("catalogo_crear"), datos_nuevos)

        # 3. Verificar: Redirección al catálogo, guardado en BD y huella de auditoría
        self.assertRedirects(respuesta, reverse("catalogo_listar"))
        nuevo = Articulo.objects.get(sku="REF-999")
        self.assertEqual(nuevo.ubicacion_fisica, "Bodega Central P2")

        auditoria = BitacoraAuditoria.objects.filter(
            accion="CREAR",
            entidad="Articulo",
            id_registro=nuevo.pk,
        ).first()
        self.assertIsNotNone(auditoria)
        self.assertEqual(auditoria.usuario, self.admin_bodega)

    # Verifica el escenario: crear insumo permite reintentar ficha si mongodb falla.
    def test_crear_insumo_permite_reintentar_ficha_si_mongodb_falla(self):
        self.client.force_login(self.admin_bodega)
        datos = {
            "sku": "REF-999",
            "descripcion": "Compresor",
            "categoria": self.cat_refrigeracion.pk,
            "unidad_medida": "unidad",
            "stock_minimo": 4,
            "stock_critico": 2,
            "especificaciones": '{"modelo": "Demo"}',
        }
        with patch("apps.catalogo.views.guardar_especificaciones", side_effect=ServerSelectionTimeoutError):
            respuesta = self.client.post(reverse("catalogo_crear"), datos, follow=True)

        insumo = Articulo.objects.get(sku=datos["sku"])
        editar = reverse("catalogo_editar", args=[insumo.pk])
        self.assertRedirects(respuesta, editar)
        self.assertContains(respuesta, "La ficha técnica quedó pendiente.")
        self.assertIsNone(insumo.mongodb_especificaciones_id)
        self.assertTrue(BitacoraAuditoria.objects.filter(id_registro=insumo.pk, accion="CREAR").exists())

        with patch("apps.catalogo.views.guardar_especificaciones", return_value=insumo.pk):
            respuesta = self.client.post(editar, datos)
        self.assertRedirects(respuesta, reverse("catalogo_listar"))
        insumo.refresh_from_db()
        self.assertEqual(insumo.mongodb_especificaciones_id, str(insumo.pk))
        self.assertEqual(Articulo.objects.filter(sku=datos["sku"]).count(), 1)

    def test_prevencion_duplicados_sku_y_codigo_barras(self):
        # Verifica que el sistema impida registrar un insumo cuyo SKU o código
        # de barras ya exista en la base de datos, mostrando 'Artículo ya registrado'.
        # 1. Preparar: Datos con SKU y código de barras idénticos a 'insumo_sin_movimientos'
        self.client.login(username="admin_bodega", password="PasswordSegura123!")
        datos_duplicados = {
            "sku": "REF-001",
            "codigo_barras": "780000000001",
            "descripcion": "Intento de Insumo Duplicado",
            "categoria": self.cat_refrigeracion.pk,
            "unidad_medida": "unidad",
            "ubicacion_fisica": "Pasillo A-1",
            "stock_minimo": 5,
            "stock_critico": 2,
        }

        # 2. Ejecutar: Intentar crear el registro duplicado
        respuesta = self.client.post(reverse("catalogo_crear"), datos_duplicados)

        # 3. Verificar: No redirige (200) y expone el mensaje de validación en el HTML
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Artículo ya registrado")

    # ==========================================================================
    # SECCIÓN 3: READ (LISTADO, BUSCADOR MULTICRITERIO Y FILTRO POR CATEGORÍA)
    # ==========================================================================

    def test_busqueda_por_texto_y_ubicacion(self):
        # Verifica que el buscador ('q') filtre coincidencias por SKU, descripción,
        # código de barras o ubicación física en bodega.
        self.client.login(username="admin_bodega", password="PasswordSegura123!")

        # Ejecutar búsqueda por ubicación física ('Estante B-4')
        resp = self.client.get(reverse("catalogo_listar"), {"q": "Estante B-4"})

        # Verificar que solo retorne el insumo ubicado en ese estante
        self.assertContains(resp, "ELE-002")
        self.assertNotContains(resp, "REF-001")

    # Verifica el escenario: articulos inactivos se ocultan por defecto y se pueden consultar.
    def test_articulos_inactivos_se_ocultan_por_defecto_y_se_pueden_consultar(self):
        self.client.force_login(self.admin_bodega)
        self.insumo_sin_movimientos.activo = False
        self.insumo_sin_movimientos.save(update_fields=["activo"])

        listado = reverse("catalogo_listar")
        self.assertNotContains(self.client.get(listado), "REF-001")
        respuesta = self.client.get(listado, {"incluir_inactivos": "1"})
        self.assertContains(respuesta, "REF-001")
        self.assertContains(respuesta, "Incluir artículos inactivos")
        self.assertContains(respuesta, "Reactivar")

    # Verifica el escenario: desactivar y reactivar articulo registra auditoria.
    def test_desactivar_y_reactivar_articulo_registra_auditoria(self):
        self.client.force_login(self.admin_bodega)
        url = reverse("catalogo_cambiar_estado", args=[self.insumo_sin_movimientos.pk])

        self.assertRedirects(
            self.client.post(url, {"activo": "0"}), reverse("catalogo_listar"),
        )
        self.insumo_sin_movimientos.refresh_from_db()
        self.assertFalse(self.insumo_sin_movimientos.activo)
        self.assertEqual(
            BitacoraAuditoria.objects.get(accion="DESACTIVAR").valor_nuevo,
            {"activo": False},
        )

        self.assertRedirects(
            self.client.post(url, {"activo": "1"}), reverse("catalogo_listar"),
        )
        self.insumo_sin_movimientos.refresh_from_db()
        self.assertTrue(self.insumo_sin_movimientos.activo)
        self.assertEqual(BitacoraAuditoria.objects.get(accion="ACTIVAR").valor_nuevo, {"activo": True})

    # Verifica el escenario: autocompletar no devuelve articulos inactivos.
    def test_autocompletar_no_devuelve_articulos_inactivos(self):
        self.client.force_login(self.admin_bodega)
        self.insumo_sin_movimientos.activo = False
        self.insumo_sin_movimientos.save(update_fields=["activo"])

        respuesta = self.client.get(
            reverse("catalogo_autocompletar"), {"q": "780000000001"},
        )
        self.assertEqual(respuesta.json()["results"], [])

    # Verifica el escenario: autocompletar busca upc ean limita resultados y no expone costos.
    def test_autocompletar_busca_upc_ean_limita_resultados_y_no_expone_costos(self):
        self.client.force_login(self.admin_bodega)
        articulo_ean = Articulo.objects.create(
            sku="EAN-001",
            codigo_barras="0780000000001",
            descripcion="Código EAN equivalente",
            categoria=self.cat_refrigeracion,
            stock_fisico=8,
            stock_comprometido=3,
            costo_promedio=999,
            precio_lista=1500,
        )
        endpoint = reverse("catalogo_autocompletar")
        respuesta = self.client.get(endpoint, {"q": "780000000001"})
        self.assertEqual(respuesta.status_code, 200)
        resultados = respuesta.json()["results"]
        ids = {resultado["id"] for resultado in resultados}
        self.assertIn(self.insumo_sin_movimientos.pk, ids)
        self.assertIn(articulo_ean.pk, ids)
        fila_ean = next(resultado for resultado in resultados if resultado["id"] == articulo_ean.pk)
        self.assertEqual(fila_ean["stock_disponible"], 5)
        self.assertNotIn("costo_promedio", fila_ean)
        self.assertNotIn("precio_lista", fila_ean)

        for indice in range(11):
            Articulo.objects.create(
                sku=f"LIM-{indice:02d}", descripcion=f"LIMITE resultado {indice}",
                categoria=self.cat_refrigeracion,
            )
        limitada = self.client.get(endpoint, {"q": "LIMITE"})
        self.assertEqual(len(limitada.json()["results"]), 10)

        self.client.force_login(self.supervisor)
        self.assertEqual(self.client.get(endpoint, {"q": "Filtro"}).status_code, 403)

    # Verifica el escenario: autocompletar requiere sesion.
    def test_autocompletar_requiere_sesion(self):
        self.assertEqual(
            self.client.get(reverse("catalogo_autocompletar"), {"q": "Filtro"}).status_code,
            302,
        )

    def test_filtro_por_categoria(self):
        # Verifica que el selector de categoría filtre únicamente los insumos
        # pertenecientes a la familia técnica seleccionada.
        self.client.login(username="admin_bodega", password="PasswordSegura123!")

        # Ejecutar filtro seleccionando la categoría 'Refrigeración'
        resp = self.client.get(
            reverse("catalogo_listar"),
            {"categoria": self.cat_refrigeracion.pk},
        )

        # Verificar que aparezca el gas refrigerante y se oculte el contactor eléctrico
        self.assertContains(resp, "REF-001")
        self.assertNotContains(resp, "ELE-002")

    # ==========================================================================
    # SECCIÓN 4: UPDATE (EDICIÓN DE INSUMO Y TRAZABILIDAD ANTES/DESPUÉS)
    # ==========================================================================

    def test_editar_insumo_registra_valor_anterior_y_nuevo(self):
        # Verifica que al editar un insumo se actualicen sus datos en PostgreSQL
        # y se respalde tanto el valor anterior como el valor nuevo en BitacoraAuditoria.
        self.client.login(username="admin_bodega", password="PasswordSegura123!")

        # 1. Preparar: Datos modificados (nueva descripción y nueva ubicación física)
        datos_editados = {
            "sku": "REF-001",
            "codigo_barras": "780000000001",
            "descripcion": "Gas Refrigerante R410A Ecológico",
            "categoria": self.cat_refrigeracion.pk,
            "unidad_medida": "cilindro",
            "ubicacion_fisica": "Pasillo Nuevo C-3",
            "stock_minimo": 12,
            "stock_critico": 6,
        }

        # 2. Ejecutar: Enviar POST a la ruta de edición del insumo
        url = reverse("catalogo_editar", args=[self.insumo_sin_movimientos.pk])
        resp = self.client.post(url, datos_editados)
        self.assertRedirects(resp, reverse("catalogo_listar"))

        # 3. Verificar: Cambios aplicados en BD y trazabilidad exacta en la bitácora
        self.insumo_sin_movimientos.refresh_from_db()
        self.assertEqual(
            self.insumo_sin_movimientos.descripcion,
            "Gas Refrigerante R410A Ecológico",
        )

        auditoria = BitacoraAuditoria.objects.filter(
            accion="EDITAR",
            id_registro=self.insumo_sin_movimientos.pk,
        ).first()
        self.assertIsNotNone(auditoria)
        self.assertEqual(auditoria.valor_anterior["ubicacion_fisica"], "Pasillo A-1")
        self.assertEqual(auditoria.valor_nuevo["ubicacion_fisica"], "Pasillo Nuevo C-3")

    # Verifica el escenario: editar lee stock despues de bloquear el insumo.
    def test_editar_lee_stock_despues_de_bloquear_el_insumo(self):
        self.client.force_login(self.admin_bodega)
        insumo = self.insumo_con_stock
        seleccionar_con_bloqueo = Articulo.objects.select_for_update

        # Simula un cambio de stock concurrente antes de que la edicion obtenga su bloqueo.
        def completar_despacho_antes_del_bloqueo():
            Articulo.objects.filter(pk=insumo.pk).update(stock_fisico=12)
            return seleccionar_con_bloqueo()

        with patch.object(
            Articulo.objects, "select_for_update", side_effect=completar_despacho_antes_del_bloqueo,
        ) as bloqueo:
            respuesta = self.client.post(reverse("catalogo_editar", args=[insumo.pk]), {
                "sku": insumo.sku,
                "codigo_barras": insumo.codigo_barras,
                "descripcion": "Descripción actualizada",
                "categoria": insumo.categoria_id,
                "unidad_medida": insumo.unidad_medida,
                "stock_minimo": insumo.stock_minimo,
                "stock_critico": insumo.stock_critico,
            })

        bloqueo.assert_called_once_with()
        self.assertRedirects(respuesta, reverse("catalogo_listar"))
        insumo.refresh_from_db()
        self.assertEqual(insumo.stock_fisico, 12)
        evento = BitacoraAuditoria.objects.get(id_registro=insumo.pk, accion="EDITAR")
        self.assertEqual(evento.valor_anterior["stock_fisico"], 12)
        self.assertEqual(evento.valor_nuevo["stock_fisico"], 12)

    # ==========================================================================
    # SECCIÓN 5: DELETE (BLOQUEO DE ELIMINACIÓN CON MOVIMIENTOS O STOCK)
    # ==========================================================================

    def test_bloquea_eliminacion_si_tiene_despachos(self):
        # Regla de Negocio (Inalterabilidad histórica): Impide eliminar un insumo
        # si ya registra salidas o movimientos asociados en la tabla Despacho.
        self.client.login(username="admin_bodega", password="PasswordSegura123!")

        # 1. Preparar: Asociar un movimiento de despacho al insumo
        Despacho.objects.create(
            articulo=self.insumo_sin_movimientos,
            obra=self.obra,
            cantidad=2,
            usuario=self.admin_bodega,
        )

        # 2. Ejecutar: Intentar eliminar el insumo mediante POST
        url = reverse("catalogo_eliminar", args=[self.insumo_sin_movimientos.pk])
        self.client.post(url)

        # 3. Verificar: El insumo NO fue eliminado de PostgreSQL
        self.assertTrue(
            Articulo.objects.filter(pk=self.insumo_sin_movimientos.pk).exists()
        )

    def test_bloquea_eliminacion_si_tiene_stock_fisico(self):
        # Regla de Negocio (Protección de inventario): Impide eliminar un insumo
        # cuyo stock físico actual sea mayor a cero (> 0).
        self.client.login(username="admin_bodega", password="PasswordSegura123!")

        # Ejecutar intento de borrado sobre insumo con 15 unidades en stock
        url = reverse("catalogo_eliminar", args=[self.insumo_con_stock.pk])
        self.client.post(url)

        # Verificar que el registro permanece intacto en la base de datos
        self.assertTrue(
            Articulo.objects.filter(pk=self.insumo_con_stock.pk).exists()
        )

    # Verifica el escenario: bloquea eliminacion si tiene movimiento cardex.
    def test_bloquea_eliminacion_si_tiene_movimiento_cardex(self):
        self.client.force_login(self.admin_bodega)
        MovimientoCardex.objects.create(
            tipo=MovimientoCardex.Tipo.INGRESO,
            articulo=self.insumo_sin_movimientos,
            cantidad=1,
            stock_resultante=1,
            usuario=self.admin_bodega,
        )

        self.client.post(reverse("catalogo_eliminar", args=[self.insumo_sin_movimientos.pk]))
        self.assertTrue(Articulo.objects.filter(pk=self.insumo_sin_movimientos.pk).exists())

    def test_elimina_insumo_sin_movimientos_ni_stock(self):
        # Verifica que un insumo creado por error (con stock 0 y sin despachos)
        # sí pueda ser eliminado, dejando constancia de sus datos previos en Bitácora.
        self.client.login(username="admin_bodega", password="PasswordSegura123!")

        # 1. Ejecutar: Confirmar eliminación de insumo limpio (stock 0, sin despachos)
        insumo_id = self.insumo_sin_movimientos.pk
        url = reverse("catalogo_eliminar", args=[insumo_id])
        self.client.post(url)

        # 2. Verificar: Se borra de Articulo, pero queda respaldado en BitacoraAuditoria
        self.assertFalse(Articulo.objects.filter(pk=insumo_id).exists())
        self.assertTrue(
            BitacoraAuditoria.objects.filter(
                accion="ELIMINAR",
                id_registro=insumo_id,
            ).exists()
        )


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class AltaArticuloTests(TestCase):
    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    def setUp(self):
        self.usuario = User.objects.create_user(username="bodega_alta")
        self.usuario.groups.add(Group.objects.create(name="Administrador de Bodega"))
        self.client.force_login(self.usuario)
        self.url = reverse("articulo_crear")
        self.datos = {
            "sku": "REV-01",
            "codigo_barras": "100100",
            "descripcion": "Insumo de prueba",
            "categoria": Categoria.objects.create(nombre="Herramientas").pk,
            "unidad_medida": "unidad",
            "stock_fisico": 10,
            "stock_minimo": 5,
            "stock_critico": 2,
        }

    # Verifica el escenario: alta registra articulo y auditoria.
    def test_alta_registra_articulo_y_auditoria(self):
        respuesta = self.client.post(self.url, self.datos)
        self.assertRedirects(respuesta, reverse("bodega_web"))
        articulo = Articulo.objects.get(sku=self.datos["sku"])
        auditoria = BitacoraAuditoria.objects.get(accion="CREAR", entidad="Articulo")
        self.assertEqual(auditoria.usuario, self.usuario)
        self.assertEqual(auditoria.id_registro, articulo.pk)
        self.assertEqual(auditoria.valor_nuevo["stock_fisico"], 10)

    # Verifica el escenario: edicion persiste numero bodega comprometido y disponible.
    def test_edicion_persiste_numero_bodega_comprometido_y_disponible(self):
        articulo = Articulo.objects.create(
            sku="UBI-01",
            descripcion="Material asignado",
            categoria=Categoria.objects.create(nombre="Almacenaje"),
            stock_fisico=20,
        )
        respuesta = self.client.post(reverse("catalogo_editar", args=[articulo.pk]), {
            "sku": articulo.sku,
            "codigo_barras": "",
            "descripcion": articulo.descripcion,
            "categoria": articulo.categoria_id,
            "unidad_medida": "unidad",
            "ubicacion_fisica": "Pasillo A",
            "numero_bodega": "B-12",
            "sector_bodega": "Norte",
            "stock_comprometido": "5",
            "stock_minimo": "4",
            "stock_critico": "2",
        })
        self.assertRedirects(respuesta, reverse("catalogo_listar"))
        articulo.refresh_from_db()
        self.assertEqual(articulo.numero_bodega, "B-12")
        self.assertEqual(articulo.stock_comprometido, 5)
        self.assertEqual(articulo.stock_disponible, 15)
        detalle = self.client.get(reverse("articulo_detalle", args=[articulo.pk]))
        self.assertContains(detalle, "B-12")
        self.assertContains(detalle, "15 unidad")

    def test_altas_muestran_el_lector_y_guardan_el_codigo_para_despacho(self):
        # Las dos pantallas de alta deben guardar el mismo campo que consulta Despacho.
        casos = (
            (self.url, reverse("bodega_web"), "REV-01", "00100100"),
            (reverse("catalogo_crear"), reverse("catalogo_listar"), "REV-02", "00100200"),
        )
        for url, destino, sku, codigo in casos:
            with self.subTest(url=url):
                pagina = self.client.get(url)
                self.assertContains(pagina, 'name="codigo_barras"')
                self.assertContains(pagina, 'data-campo-destino="id_codigo_barras"')
                self.assertContains(pagina, "Escanear código de barras")
                self.assertContains(pagina, "js/lector_codigo.js")

                respuesta = self.client.post(url, {**self.datos, "sku": sku, "codigo_barras": codigo})
                self.assertRedirects(respuesta, destino)
                articulo = Articulo.objects.get(sku=sku)
                self.assertEqual(articulo.codigo_barras, codigo)
                consulta = self.client.get(reverse("articulo_por_codigo"), {"codigo": codigo})
                self.assertEqual(consulta.status_code, 200)
                self.assertEqual(consulta.json()["id"], articulo.pk)

    # Verifica el escenario: rechaza sku y codigo de barras duplicados.
    def test_rechaza_sku_y_codigo_de_barras_duplicados(self):
        self.client.post(self.url, self.datos)
        for cambios in ({"codigo_barras": "100200"}, {"sku": "REV-02"}):
            with self.subTest(cambios=cambios):
                respuesta = self.client.post(self.url, {**self.datos, **cambios})
                self.assertContains(respuesta, "Artículo ya registrado")
        self.assertEqual(Articulo.objects.count(), 1)
        self.assertEqual(BitacoraAuditoria.objects.count(), 1)

    # Verifica el escenario: rechaza duplicados con otras mayusculas y conserva el escaneo.
    def test_rechaza_duplicados_con_otras_mayusculas_y_conserva_el_escaneo(self):
        datos = {**self.datos, "codigo_barras": "ab-001"}
        self.assertRedirects(self.client.post(self.url, datos), reverse("bodega_web"))
        articulo = Articulo.objects.get()
        self.assertEqual(articulo.codigo_barras, "AB-001")
        consulta = self.client.get(reverse("articulo_por_codigo"), {"codigo": "ab-001"})
        self.assertEqual(consulta.json()["id"], articulo.pk)
        for cambios in ({"sku": "rev-01", "codigo_barras": "AB-002"}, {"sku": "REV-02"}):
            with self.subTest(cambios=cambios):
                self.assertContains(self.client.post(self.url, {**datos, **cambios}), "Artículo ya registrado")
        self.assertEqual(Articulo.objects.count(), 1)
