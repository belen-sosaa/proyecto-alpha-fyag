from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count
from django.shortcuts import render

from apps.catalogo.consultas import filtrar_insumos
from apps.despachos.models import Despacho
from apps.empleados.contexto import contexto_operativo
from apps.empleados.roles import ADMIN_BODEGA

from .models import (
    BitacoraAuditoria,
    Categoria,
    ConteoInventario,
    MovimientoCardex,
)


@login_required
def vista_bodega(request):
    contexto = contexto_operativo(request.user)
    permisos = contexto["perm"]
    menu = contexto["modulos_operativos"]
    modulo = next(
        (clave for clave in menu if clave in {"bodega", "auditoria"}),
        None,
    )
    if modulo != "bodega":
        raise PermissionDenied

    contexto.update(modulo_actual=menu[modulo], titulo_panel=menu[modulo]["nombre"])

    if permisos["ver_catalogo"]:
        busqueda = request.GET.get("q", "").strip()
        categoria_id = request.GET.get("categoria", "").strip()
        existencias = Paginator(
            filtrar_insumos(busqueda, categoria_id),
            25,
        ).get_page(request.GET.get("pagina"))
        contexto.update(
            existencias=existencias,
            categorias=Categoria.objects.order_by("nombre"),
            q=busqueda,
            categoria_seleccionada=categoria_id,
            total_existencias=existencias.paginator.count,
        )

    if permisos["despachar"]:
        despachos = Despacho.objects.filter(tipo_movimiento__iexact="DESPACHO")
        if contexto["rol_actual"] != ADMIN_BODEGA and not permisos["consultar_despachos"]:
            despachos = despachos.filter(usuario=request.user)
        contexto["ultimo_despacho"] = despachos.select_related(
            "articulo", "obra",
        ).order_by("-fecha_despacho", "-pk").first()

    if permisos["registrar_merma"] or permisos["registrar_devolucion"]:
        tipos_egreso = []
        if permisos["registrar_merma"]:
            tipos_egreso.append(MovimientoCardex.Tipo.MERMA)
        if permisos["registrar_devolucion"]:
            tipos_egreso.append(MovimientoCardex.Tipo.DEVOLUCION)
        egresos = MovimientoCardex.objects.filter(tipo__in=tipos_egreso)
        if not permisos["reporte_cardex"]:
            egresos = egresos.filter(usuario=request.user)
        contexto["ultimo_egreso"] = egresos.select_related(
            "articulo",
        ).order_by("-fecha_hora", "-pk").first()

    if permisos["ver_conteos"]:
        contexto["ultimo_conteo"] = (
            ConteoInventario.objects.annotate(articulos_contados=Count("detalles"))
            .order_by("-fecha_hora", "-pk")
            .first()
        )
    return render(request, "bodega/bodega.html", contexto)
<<<<<<< HEAD
=======


@login_required
def vista_auditoria(request):
    contexto = contexto_operativo(request.user)
    modulo = contexto["modulos_operativos"].get("auditoria")
    if modulo is None:
        raise PermissionDenied
    contexto.update(
        modulo_actual=modulo,
        titulo_panel=modulo["nombre"],
        eventos=BitacoraAuditoria.objects.select_related("usuario").order_by(
            "-fecha_hora", "-pk",
        )[:20],
    )
    return render(request, "bodega/bodega.html", contexto)


@login_required
def vista_cardex(request):
    contexto = contexto_operativo(request.user)
    auditoria = contexto["modulos_operativos"].get("auditoria")
    if auditoria is None:
        raise PermissionDenied
    movimientos = BitacoraAuditoria.objects.select_related("usuario").order_by("-fecha_hora", "-pk")
    contexto.update(
        modulo_actual=auditoria,
        titulo_panel="Cardex de movimientos",
        pagina=Paginator(movimientos, 25).get_page(request.GET.get("pagina")),
        entidades_de_compra={"FacturaCompra", "DetalleFactura", "DetalleFacturaCompra"},
    )
    return render(request, "bodega/cardex.html", contexto)
>>>>>>> 65fe62c (feat(ui): refinar modo oscuro, impresion, efectos de panel y guias)
