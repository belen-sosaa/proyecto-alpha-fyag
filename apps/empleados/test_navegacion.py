from django.contrib.auth.models import Group, User
from django.test import TestCase
from django.urls import reverse

from .contexto import contexto_operativo
from .roles import GERENTE, ADMIN_BODEGA, BODEGUERO, FINANZAS, SUPERVISOR, AUDITOR, RRHH, ADMIN_TI


class NavegacionAgrupadaTests(TestCase):
    def test_secciones_y_destinos_por_rol(self):
        casos = {
            GERENTE: ({"inicio", "bodega", "finanzas", "administracion", "reportes"}, 3, 4),
            ADMIN_BODEGA: ({"inicio", "bodega", "finanzas", "reportes"}, 3, 3),
            BODEGUERO: ({"inicio", "bodega", "finanzas", "reportes"}, 3, 1),
            FINANZAS: ({"inicio", "bodega", "finanzas", "reportes"}, 2, 4),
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
                self.assertEqual(len(modulos.get("bodega", {}).get("subnavegacion", [])), bodega)
                financiero = modulos.get("finanzas", modulos.get("compras", modulos.get("auditoria", {})))
                self.assertEqual(len(financiero.get("subnavegacion", [])), finanzas)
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

    def test_regreso_a_finanzas_solo_dentro_de_sus_secciones(self):
        usuario = User.objects.create_user(username="regreso_finanzas")
        usuario.groups.add(Group.objects.get_or_create(name=GERENTE)[0])
        self.client.force_login(usuario)
        enlace = f'<a class="boton boton-secundario volver-modulo" href="{reverse("finanzas")}">Volver a Finanzas</a>'
        self.assertNotContains(self.client.get(reverse("finanzas")), enlace)
        for ruta in ("auditoria", "compras", "entidades", "ultimos_precios"):
            with self.subTest(ruta=ruta):
                self.assertContains(self.client.get(reverse(ruta)), enlace, count=1)
