from django.urls import reverse

from apps.bodega.models import Articulo

from .models import PerfilUsuario
from .roles import ACCESO, permisos_de


MODULOS_OPERATIVOS = (
    ("inicio", "Inicio", "fa-gauge-high", "inicio"),
    ("bodega", "Bodega", "fa-warehouse", "bodega_web"),
    ("despacho", "Despachos", "fa-truck-fast", "despachos"),
    ("catalogo", "Catálogo", "fa-boxes-stacked", "catalogo_listar"),
    ("auditoria", "Auditoría", "fa-clipboard-check", "auditoria"),
    ("compras", "Compras", "fa-cart-shopping", "compras"),
    ("finanzas", "Finanzas", "fa-coins", "finanzas"),
    ("administracion", "Empleados", "fa-users", "empleados:empleados"),
    ("reportes", "Reportes", "fa-chart-bar", "reportes:inicio"),
)

MODULOS_DEL_PANEL = {"bodega", "auditoria", "compras", "finanzas"}


def contexto_operativo(usuario):
    permisos = permisos_de(usuario)
    rol = permisos["rol"]
    accesos = ACCESO.get(rol, ())
    recepcion = permisos["firmar_recepcion"]
    visibles = {
        "inicio": True,
        "bodega": (
            permisos["despachar"]
            or permisos["registrar_merma"]
            or permisos["registrar_devolucion"]
        ),
        "despacho": permisos["despachar"] or permisos["consultar_despachos"] or recepcion,
        "catalogo": permisos["ver_catalogo"],
        "auditoria": "cardex" in accesos,
        "compras": "compras" in accesos,
        "finanzas": permisos["ver_costos"],
        "administracion": permisos["ver_empleados"],
        "reportes": any(
            permisos[f"reporte_{tipo}"]
            for tipo in ("ingresos", "egresos", "inventario", "cardex")
        ),
    }
    menu = {
        clave: {"clave": clave, "nombre": nombre, "icono": icono, "url": reverse(ruta)}
        for clave, nombre, icono, ruta in MODULOS_OPERATIVOS if visibles[clave]
    }
    if recepcion and not permisos["despachar"]:
        menu["despacho"]["nombre"] = "Recepción de despachos"
    return {
        "panel_operativo": True,
        "articulos": Articulo.objects.filter(activo=True).order_by("sku") if permisos["despachar"] else (),
        "rol_actual": rol,
        "perm": permisos,
        "perfil_usuario": PerfilUsuario.objects.filter(usuario_id=usuario.pk).only(
            "foto_perfil",
        ).first(),
        "recepcion": recepcion,
        "modulos_operativos": menu,
    }
