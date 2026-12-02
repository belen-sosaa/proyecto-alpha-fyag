import json
from unittest.mock import Mock, patch

from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse
from pymongo.errors import PyMongoError, ServerSelectionTimeoutError

from apps.bodega.models import Articulo, BitacoraAuditoria, Categoria


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class EspecificacionesMongoCatalogoTests(TestCase):
    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    @classmethod
    def setUpTestData(cls):
        cls.admin_bodega = User.objects.create_user(
            username="admin_specs",
            password="PasswordSegura123!",
        )
        cls.admin_bodega.groups.add(Group.objects.get_or_create(name="Administrador de Bodega")[0])

        cls.categoria = Categoria.objects.create(nombre="Climatización")
        cls.articulo = Articulo.objects.create(
            sku="SPEC-001",
            codigo_barras="780123450001",
            descripcion="Compresor Scroll 5HP",
            categoria=cls.categoria,
            unidad_medida="unidad",
            ubicacion_fisica="Pasillo C-2",
            stock_fisico=8,
            stock_minimo=3,
            stock_critico=1,
        )

    # Prepara usuarios y registros de prueba para ejecutar los escenarios con un estado conocido.
    def setUp(self):
        self.client.force_login(self.admin_bodega)

    # Verifica el escenario: articulo detalle muestra especificaciones desde mongodb.
    def test_articulo_detalle_muestra_especificaciones_desde_mongodb(self):
        documento = {
            "_id": self.articulo.pk,
            "id_articulo": self.articulo.pk,
            "caracteristicas": {
                "marca": "Danfoss",
                "voltaje": 380,
                "trifasico": True,
                "observacion": None,
            },
        }
        with patch("apps.catalogo.views.obtener_especificaciones", return_value=documento) as mock_obtener:
            respuesta = self.client.get(reverse("articulo_detalle", args=[self.articulo.pk]))

        mock_obtener.assert_called_once_with(self.articulo.pk)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Especificaciones técnicas")
        self.assertContains(respuesta, "Danfoss")
        self.assertContains(respuesta, "380")
        self.assertContains(respuesta, "trifasico")
        self.assertContains(respuesta, "Sí")

    # Verifica el escenario: articulo detalle sin especificaciones no muestra seccion ni error.
    def test_articulo_detalle_sin_especificaciones_no_muestra_seccion_ni_error(self):
        with patch("apps.catalogo.views.obtener_especificaciones", return_value=None):
            respuesta = self.client.get(reverse("articulo_detalle", args=[self.articulo.pk]))

        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, "Especificaciones técnicas")
        self.assertNotContains(respuesta, "No se pudieron cargar las especificaciones")

    # Verifica el escenario: catalogo editar precarga especificaciones y guarda cambios.
    def test_catalogo_editar_precarga_especificaciones_y_guarda_cambios(self):
        caracteristicas = {"marca": "Danfoss", "refrigerante": "R410A", "voltaje": 220}
        documento = {"_id": self.articulo.pk, "caracteristicas": caracteristicas}
        url = reverse("catalogo_editar", args=[self.articulo.pk])

        with patch("apps.catalogo.views.obtener_especificaciones", return_value=documento) as mock_obtener:
            respuesta_get = self.client.get(url)

        mock_obtener.assert_called_once_with(self.articulo.pk)
        self.assertEqual(respuesta_get.status_code, 200)
        self.assertEqual(respuesta_get.context["form"].initial["especificaciones"], caracteristicas)
        self.assertContains(respuesta_get, "Danfoss")
        self.assertContains(respuesta_get, "R410A")

        nuevas_specs = {"marca": "Danfoss", "refrigerante": "R404A", "voltaje": 380}
        with patch("apps.catalogo.views.guardar_especificaciones", return_value=self.articulo.pk) as mock_guardar:
            respuesta_post = self.client.post(url, {
                "sku": self.articulo.sku,
                "codigo_barras": self.articulo.codigo_barras,
                "descripcion": "Compresor Scroll 5HP Actualizado",
                "categoria": self.categoria.pk,
                "unidad_medida": "unidad",
                "ubicacion_fisica": "Pasillo C-2",
                "numero_bodega": "",
                "sector_bodega": "",
                "stock_comprometido": "0",
                "stock_minimo": "3",
                "stock_critico": "1",
                "especificaciones": json.dumps(nuevas_specs),
            })

        self.assertRedirects(respuesta_post, reverse("catalogo_listar"))
        mock_guardar.assert_called_once_with(self.articulo.pk, nuevas_specs)
        self.articulo.refresh_from_db()
        self.assertEqual(self.articulo.mongodb_especificaciones_id, str(self.articulo.pk))
        self.assertTrue(
            BitacoraAuditoria.objects.filter(
                accion="EDITAR",
                entidad="Articulo",
                id_registro=self.articulo.pk,
            ).exists()
        )

    # Verifica el escenario: especificaciones pueden crearse y actualizarse con id relacional.
    def test_especificaciones_pueden_crearse_y_actualizarse_con_id_relacional(self):
        coleccion = Mock()
        with patch("apps.catalogo.especificaciones.obtener_base") as mock_base:
            mock_base.return_value.__getitem__.return_value = coleccion
            from apps.catalogo.especificaciones import guardar_especificaciones

            primera = {"marca": "Danfoss", "modelo": "A1"}
            segunda = {"marca": "Danfoss", "modelo": "A2"}
            guardar_especificaciones(self.articulo.pk, primera)
            guardar_especificaciones(self.articulo.pk, segunda)

        self.assertEqual(coleccion.update_one.call_count, 2)
        for llamada, caracteristicas in zip(coleccion.update_one.call_args_list, (primera, segunda)):
            filtro, cambios = llamada.args
            self.assertEqual(filtro, {"_id": self.articulo.pk})
            self.assertTrue(llamada.kwargs["upsert"])
            self.assertEqual(cambios["$set"]["id_articulo"], self.articulo.pk)
            self.assertEqual(cambios["$set"]["caracteristicas"], caracteristicas)

    # Verifica el escenario: tolerancia a fallos mongodb en detalle y edicion.
    def test_tolerancia_a_fallos_mongodb_en_detalle_y_edicion(self):
        url_detalle = reverse("articulo_detalle", args=[self.articulo.pk])
        url_editar = reverse("catalogo_editar", args=[self.articulo.pk])

        with (
            patch("apps.catalogo.views.obtener_especificaciones", side_effect=ServerSelectionTimeoutError("Timeout")),
            self.assertLogs("apps.catalogo.views", level="WARNING"),
        ):
            resp_detalle = self.client.get(url_detalle)

        self.assertEqual(resp_detalle.status_code, 200)
        self.assertContains(resp_detalle, self.articulo.descripcion)
        self.assertContains(resp_detalle, "No se pudieron cargar las especificaciones técnicas en este momento.")

        with (
            patch("apps.catalogo.views.obtener_especificaciones", side_effect=PyMongoError("Conexión rechazada")),
            self.assertLogs("apps.catalogo.views", level="WARNING"),
        ):
            resp_editar = self.client.get(url_editar)

        self.assertEqual(resp_editar.status_code, 200)
        self.assertContains(resp_editar, self.articulo.descripcion)
        self.assertContains(resp_editar, "No se pudieron cargar las especificaciones técnicas desde MongoDB.")
        self.assertIsNone(resp_editar.context["form"].initial.get("especificaciones"))
