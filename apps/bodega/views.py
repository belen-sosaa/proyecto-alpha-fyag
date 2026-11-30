from zoneinfo import ZoneInfo

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Count
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from apps.catalogo.consultas import filtrar_insumos
from apps.despachos.models import Despacho
from apps.empleados.contexto import contexto_operativo
from apps.empleados.roles import ADMIN_BODEGA
from apps.reportes.forms import RangoFechasForm
from apps.reportes.utils.export_excel import export_workbook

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


class FiltroAuditoria(RangoFechasForm):
    fecha_desde = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    fecha_hasta = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    usuario = forms.CharField(required=False, max_length=150, label="Usuario")
    evento = forms.ChoiceField(required=False, label="Evento")

    def __init__(self, datos):
        super().__init__(datos)
        acciones = BitacoraAuditoria.objects.order_by("accion").values_list("accion", flat=True).distinct()
        self.fields["evento"].choices = [("", "Todos"), *((accion, accion) for accion in acciones)]


@login_required
@require_GET
@never_cache
def vista_auditoria(request, exportar=False):
    contexto = contexto_operativo(request.user)
    modulo = contexto["modulos_operativos"].get("auditoria")
    if modulo is None:
        raise PermissionDenied
    filtro = FiltroAuditoria(request.GET)
    eventos = BitacoraAuditoria.objects.select_related("usuario").order_by("-fecha_hora", "-pk")
    parametros = request.GET.copy()
    parametros.pop("pagina", None)
    with timezone.override(ZoneInfo("America/Santiago")):
        if filtro.is_valid():
            datos = filtro.cleaned_data
            for campo, consulta in (
                ("fecha_desde", "fecha_hora__date__gte"),
                ("fecha_hasta", "fecha_hora__date__lte"),
                ("usuario", "usuario__username__icontains"),
                ("evento", "accion"),
            ):
                if datos[campo]:
                    eventos = eventos.filter(**{consulta: datos[campo]})
            if exportar:
                filas = (
                    (evento.fecha_hora, evento.usuario.get_username() if evento.usuario_id else "",
                     evento.accion, evento.entidad, evento.id_registro, evento.detalle)
                    for evento in eventos.iterator()
                )
                return export_workbook(
                    "Bitácora de auditoría", ("Fecha", "Usuario", "Evento", "Entidad", "ID", "Detalle"),
                    filas, None, datos, "bitacora-auditoria.xlsx",
                )
        else:
            eventos = eventos.none()
        pagina = Paginator(eventos, 20).get_page(request.GET.get("pagina"))
        pagina.object_list = list(pagina.object_list)
    contexto.update(
        modulo_actual=modulo,
        titulo_panel=modulo["nombre"],
        eventos=pagina.object_list,
        pagina_auditoria=pagina,
        filtro_auditoria=filtro,
        parametros_auditoria=parametros.urlencode(),
    )
    return render(request, "bodega/bodega.html", contexto, status=400 if exportar else 200)
