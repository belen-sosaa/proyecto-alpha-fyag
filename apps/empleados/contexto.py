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
    ("compras", "Entradas", "fa-cart-shopping", "compras"),
    ("finanzas", "Finanzas", "fa-coins", "finanzas"),
    ("administracion", "Empleados", "fa-users", "empleados:empleados"),
    ("reportes", "Reportes", "fa-chart-bar", "reportes:inicio"),
)

MODULOS_DEL_PANEL = {"bodega", "auditoria", "compras", "finanzas"}


# Construye menu y submenus segun facultades, manteniendo las rutas existentes de cada modulo.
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
            or permisos["consultar_despachos"]
            or recepcion
            or permisos["ver_catalogo"]
            or permisos["ver_conteos"]
            or "cardex" in accesos
            or "compras" in accesos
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
    # Las claves de las vistas conservan sus permisos. El sidebar agrupa sus accesos.
    # Cada enlace secundario conserva su permiso aunque comparta modulo con otros enlaces.
    secundarios = {
        "bodega": [
            ("Recepción de despachos" if recepcion and not permisos["despachar"] else "Despachos", "despachos", visibles["despacho"]),
            ("Uso interno", "uso_interno_crear", permisos["registrar_merma"]),
            ("Ajuste de stock", "ajuste_crear", permisos["registrar_devolucion"]),
            ("Entradas", "compras", visibles["compras"]),
            ("Conteos", "conteos", permisos["ver_conteos"]),
            ("Catálogo", "catalogo_listar", permisos["ver_catalogo"]),
        ],
        "finanzas": [
            ("Reposición", "reposiciones", permisos["solicitar_reposicion"] or permisos["resolver_reposicion"]),
            ("Auditoría", "auditoria", visibles["auditoria"]),
            ("Clientes y Proveedores", "entidades", permisos["gestionar_entidades"]),
            ("Últimos precios", "ultimos_precios", permisos["ver_costos"]),
        ],
    }
    secundarios = {
        grupo: [{"nombre": nombre, "url": reverse(ruta)}
                for nombre, ruta, permitido in opciones if permitido]
        for grupo, opciones in secundarios.items()
    }
    padres = {"despacho": "bodega", "catalogo": "bodega", "auditoria": "finanzas", "compras": "bodega"}
    for clave, modulo in menu.items():
        modulo["grupo"] = padres.get(clave, clave)
        modulo["subnavegacion"] = secundarios.get(modulo["grupo"], [])
    sidebar = []
    for clave in ("inicio", "bodega", "finanzas", "administracion", "reportes"):
        if clave in menu:
            sidebar.append(menu[clave])
        elif secundarios.get(clave):
            nombre = "Bodega" if clave == "bodega" else "Finanzas"
            sidebar.append({"clave": clave, "nombre": nombre,
                            "icono": "fa-warehouse" if clave == "bodega" else "fa-coins",
                            "url": secundarios[clave][0]["url"]})
    return {
        "menu_principal": sidebar,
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
