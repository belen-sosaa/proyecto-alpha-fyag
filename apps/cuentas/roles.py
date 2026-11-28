from django.urls import NoReverseMatch, reverse


GERENTE = "Gerente"
ADMIN_TI = "Administrador TI"
ADMIN_BODEGA = "Administrador de Bodega"
BODEGUERO = "Bodeguero"
FINANZAS = "Administrativo de Finanzas"
SUPERVISOR = "Supervisor de Obra"
AUDITOR = "Auditor"
RRHH = "Encargado de Recursos Humanos"
ADMIN_GENERAL_LEGADO = "Administrador General"

ROLES = (GERENTE, ADMIN_TI, ADMIN_BODEGA, BODEGUERO, FINANZAS, SUPERVISOR, AUDITOR, RRHH)
SIN_ROL = "Sin rol"

# Cada módulo define su etiqueta, icono, ruta y descripción.
MODULOS = {
    "panel": ("Inicio", "fa-gauge-high", "inicio", "Alertas y resumen de la sesión"),
    "catalogo": ("Catálogo", "fa-boxes-stacked", "catalogo_listar", "Consulta de existencias"),
    "cardex": ("Cardex", "fa-clipboard-check", "cardex", "Auditoría de movimientos"),
    "despacho": ("Despachos", "fa-truck-fast", "despachos", "Salidas a obra"),
    "merma": ("Mermas", "fa-triangle-exclamation", "merma_crear", "Bajas con justificación"),
    "compras": ("Compras", "fa-file-invoice-dollar", "compras", "Presupuestos y órdenes"),
    "usuarios": ("Usuarios", "fa-users-gear", "usuarios", "Gestión de cuentas"),
    "administracion": ("Empleados", "fa-users", "empleados:empleados", "Recursos Humanos"),
}

ACCESO = {
    GERENTE: tuple(MODULOS),
    RRHH: ("panel", "administracion"),
    ADMIN_TI: ("panel",),
    ADMIN_BODEGA: ("panel", "catalogo", "cardex", "despacho", "merma", "compras"),
    BODEGUERO: ("panel", "catalogo", "despacho", "merma", "compras"),
    FINANZAS: ("panel", "compras", "cardex"),
    SUPERVISOR: ("panel", "despacho"),
    AUDITOR: ("panel", "cardex", "catalogo"),
    ADMIN_GENERAL_LEGADO: ("panel", "catalogo", "cardex"),
}

FACULTADES = {
    "ver_catalogo": (GERENTE, ADMIN_BODEGA, BODEGUERO, FINANZAS, AUDITOR, ADMIN_GENERAL_LEGADO),
    "emitir_oc": (FINANZAS,),
    "crear_presupuesto": (BODEGUERO, ADMIN_BODEGA),
    "registrar_merma": (BODEGUERO, ADMIN_BODEGA),
    "registrar_uso_interno": (BODEGUERO, ADMIN_BODEGA),
    "registrar_cambio": (BODEGUERO, ADMIN_BODEGA),
    "registrar_devolucion": (ADMIN_BODEGA,),
    "ingresar_articulo": (ADMIN_BODEGA, ADMIN_GENERAL_LEGADO),
    "editar_articulo": (ADMIN_BODEGA, ADMIN_GENERAL_LEGADO),
    "eliminar_articulo": (ADMIN_BODEGA, ADMIN_GENERAL_LEGADO),
    "gestionar_usuarios": (GERENTE,),
    "ver_empleados": (RRHH, GERENTE),
    "gestionar_empleados": (RRHH,),
    "ver_costos": (GERENTE, FINANZAS, ADMIN_BODEGA),
    "despachar": (BODEGUERO, ADMIN_BODEGA),
    "consultar_despachos": (FINANZAS, GERENTE),
    "gestionar_entidades": (FINANZAS,),
    "gestionar_obras": (ADMIN_BODEGA,),
    "firmar_recepcion": (SUPERVISOR,),
    "registrar_conteo": (BODEGUERO, ADMIN_BODEGA),
    "finalizar_conteo": (BODEGUERO, ADMIN_BODEGA),
    "ver_conteos": (BODEGUERO, ADMIN_BODEGA, GERENTE, AUDITOR),
    "registrar_factura": (FINANZAS, ADMIN_BODEGA),
    "confirmar_ingreso": (BODEGUERO, ADMIN_BODEGA),
    "reporte_ingresos": (GERENTE, AUDITOR, FINANZAS, ADMIN_BODEGA),
    "reporte_egresos": (GERENTE, AUDITOR, ADMIN_BODEGA, BODEGUERO),
    "reporte_inventario": (GERENTE, AUDITOR, ADMIN_BODEGA, BODEGUERO),
    "reporte_cardex": (AUDITOR, ADMIN_BODEGA, FINANZAS, ADMIN_GENERAL_LEGADO),
}


def rol_principal(user):
    # Devuelve el primer grupo reconocido en orden de creación.
    if not user or not user.is_authenticated:
        return SIN_ROL

    grupos = (
        user.groups.filter(name__in=(*ROLES, ADMIN_GENERAL_LEGADO))
        .order_by("pk")
        .values_list("name", flat=True)
    )
    if GERENTE in grupos:
        return GERENTE
    for grupo in grupos:
        if grupo in ROLES:
            return grupo
    return ADMIN_GENERAL_LEGADO if ADMIN_GENERAL_LEGADO in grupos else SIN_ROL


def claves_de(user):
    # Devuelve las claves de navegación del rol principal.
    # Obtiene las opciones de navegación que corresponden al rol principal de la cuenta.
    return ACCESO.get(rol_principal(user), ())


def modulos_de(user):
    # Prepara los módulos habilitados para las plantillas.
    modulos = []
    for clave in claves_de(user):
        etiqueta, icono, nombre_ruta, descripcion = MODULOS[clave]
        try:
            url = reverse(nombre_ruta)
        except NoReverseMatch:
            url = "#"
        modulos.append({
            "clave": clave,
            "etiqueta": etiqueta,
            "icono": icono,
            "url": url,
            "descripcion": descripcion,
        })
    return modulos


def permisos_de(user):
    # Devuelve el rol y sus facultades para las plantillas.
    rol = rol_principal(user)
    return {"rol": rol, **{clave: rol == GERENTE or rol in roles for clave, roles in FACULTADES.items()}}


def puede(user, facultad):
    # Responde si la cuenta puede realizar una acción concreta, como despachar o consultar costos.
    return permisos_de(user).get(facultad, False) is True
