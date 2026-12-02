from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from .contexto import contexto_operativo
from .roles import GERENTE, ADMIN_BODEGA, BODEGUERO, FINANZAS, SUPERVISOR, AUDITOR, RRHH, ADMIN_TI


# Agrupa escenarios de regresion para comprobar las reglas de este modulo con datos aislados.
class NavegacionAgrupadaTests(TestCase):
    # Verifica el escenario: secciones y destinos por rol.
    def test_secciones_y_destinos_por_rol(self):
        casos = {
            GERENTE: ({"inicio", "bodega", "finanzas", "administracion", "reportes"}, 6, 4),
            ADMIN_BODEGA: ({"inicio", "bodega", "finanzas", "reportes"}, 6, 3),
            BODEGUERO: ({"inicio", "bodega", "reportes"}, 5, 0),
            FINANZAS: ({"inicio", "bodega", "finanzas", "reportes"}, 3, 4),
            SUPERVISOR: ({"inicio", "bodega"}, 1, 0),
            AUDITOR: ({"inicio", "bodega", "finanzas", "reportes"}, 2, 1),
            RRHH: ({"inicio", "administracion"}, 0, 0),
            ADMIN_TI: ({"inicio"}, 0, 0),
        }
        for indice, (rol, (secciones, bodega, finanzas)) in enumerate(casos.items()):
            with self.subTest(rol=rol):
                usuario = User.objects.create_user(username=f"menu{indice}")
                usuario.groups.add(Group.objects.get_or_create(name=rol)[0])
                contexto = contexto_operativo(usuario)
                self.assertEqual({m["clave"] for m in contexto["menu_principal"]}, secciones)
                modulos = contexto["modulos_operativos"]
                secciones_bodega = modulos.get("bodega", {}).get("subnavegacion", [])
                self.assertEqual(len(secciones_bodega), bodega)
                nombres_bodega = {enlace["nombre"] for enlace in secciones_bodega}
                self.assertEqual("Uso interno" in nombres_bodega, contexto["perm"]["registrar_merma"])
                self.assertEqual("Ajuste de stock" in nombres_bodega, contexto["perm"]["registrar_devolucion"])
                self.assertEqual(
                    "Entradas" in nombres_bodega,
                    contexto["perm"]["registrar_factura"] or contexto["perm"]["confirmar_ingreso"],
                )
                financiero = modulos.get("finanzas", modulos.get("auditoria", {}))
                self.assertEqual(len(financiero.get("subnavegacion", [])), finanzas)
                self.assertNotIn(
                    reverse("compras"),
                    [enlace["url"] for enlace in financiero.get("subnavegacion", [])],
                )
                self.client.force_login(usuario)
                for modulo in contexto["menu_principal"]:
                    self.assertEqual(self.client.get(modulo["url"]).status_code, 200)
                destinos = {e["url"] for m in modulos.values() for e in m["subnavegacion"]}
                for destino in destinos:
                    self.assertEqual(self.client.get(destino).status_code, 200, destino)
                respuesta = self.client.get(reverse("inicio"))
                sidebar = respuesta.content.decode().split('class="modulos-operativos"')[1].split("</nav>")[0]
                self.assertNotIn("> Compras</a>", sidebar)
                self.assertNotIn("> Despachos</a>", sidebar)
                self.assertNotIn("> Uso interno</a>", sidebar)
                self.assertNotIn("> Ajuste de stock</a>", sidebar)
                self.assertNotIn("> Entradas</a>", sidebar)

    # Verifica el escenario: regreso a finanzas solo dentro de sus secciones.
    def test_regreso_a_finanzas_solo_dentro_de_sus_secciones(self):
        usuario = User.objects.create_user(username="regreso_finanzas")
        usuario.groups.add(Group.objects.get_or_create(name=GERENTE)[0])
        self.client.force_login(usuario)
        enlace = f'<a class="boton boton-secundario volver-modulo" href="{reverse("finanzas")}">Volver a Finanzas</a>'
        self.assertNotContains(self.client.get(reverse("finanzas")), enlace)
        self.assertNotContains(self.client.get(reverse("compras")), enlace)
        for ruta in ("auditoria", "entidades", "ultimos_precios"):
            with self.subTest(ruta=ruta):
                self.assertContains(self.client.get(reverse(ruta)), enlace, count=1)
        entradas = self.client.get(reverse("vista_registrar_compra"))
        self.assertContains(entradas, f'href="{reverse("compras")}" aria-current="page">Entradas</a>')
        self.assertEqual(entradas.context["modulo_actual"]["grupo"], "bodega")

    # Verifica el escenario: dashboard usa las rutas canonicas de catalogo y despachos.
    def test_dashboard_usa_las_rutas_canonicas_de_catalogo_y_despachos(self):
        usuario = User.objects.create_user(username="dashboard_canonico")
        usuario.groups.add(Group.objects.get_or_create(name=ADMIN_BODEGA)[0])
        self.client.force_login(usuario)

        respuesta = self.client.get(reverse("inicio"))

        self.assertContains(respuesta, f'href="{reverse("catalogo_listar")}"')
        self.assertNotContains(respuesta, f'href="{reverse("inventario")}"')
        self.assertContains(respuesta, f'href="{reverse("despachos")}"')
