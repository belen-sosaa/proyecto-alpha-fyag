from zoneinfo import ZoneInfo

from django import forms
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

from apps.catalogo.consultas import filtrar_insumos
from apps.compras.models import EntidadComercial
from apps.despachos.models import Despacho
from apps.empleados.contexto import contexto_operativo
from apps.empleados.roles import ADMIN_BODEGA
from apps.reportes.forms import RangoFechasForm
from apps.reportes.utils.export_excel import export_workbook

from .models import (
    Articulo,
    BitacoraAuditoria,
    Categoria,
    ConteoInventario,
    DetalleConteoInventario,
    MovimientoCardex,
)
from .respaldo import documento_cardex, encolar_respaldo_cardex


MAX_STOCK = 2**31 - 1


# Distingue un rechazo de inventario de un fallo tecnico de la base de datos.
class StockInsuficiente(Exception):
    pass


# Bloquea existencias y guarda descuento, movimiento, bitacora y envio como una unidad atomica.
def _guardar_egreso(usuario, tipo, datos):
    cantidad = datos["cantidad"]
    proveedor = datos.get("proveedor_id")
    with transaction.atomic():
        articulo = Articulo.objects.select_for_update().get(pk=datos["articulo_id"].pk)
        stock_anterior = articulo.stock_fisico
        if cantidad > articulo.stock_disponible:
            raise StockInsuficiente("La cantidad supera el stock disponible.")
        if proveedor:
            proveedor = EntidadComercial.proveedores().get(pk=proveedor.pk)
        articulo.stock_fisico -= cantidad
        articulo.save(update_fields=["stock_fisico"])
        movimiento = MovimientoCardex.objects.create(
            tipo=tipo, articulo=articulo, cantidad=cantidad, usuario=usuario,
            proveedor=proveedor, stock_resultante=articulo.stock_fisico,
            justificacion=datos["justificacion"], documento_referencia=datos.get("documento_referencia", ""),
        )
        BitacoraAuditoria.objects.create(
            usuario=usuario, accion="CREAR", entidad="MovimientoCardex", id_registro=movimiento.pk,
            valor_anterior={"stock_fisico": stock_anterior},
            valor_nuevo={
                "tipo": tipo, "articulo_id": articulo.pk, "cantidad": cantidad,
                "proveedor_id": movimiento.proveedor_id, "stock_fisico": articulo.stock_fisico,
                "documento_referencia": movimiento.documento_referencia,
            },
            detalle=movimiento.justificacion,
        )
        respaldo = documento_cardex(
            movimiento, operacion=tipo.lower(), sku=articulo.sku,
            documento_referencia=movimiento.documento_referencia,
        )
        encolar_respaldo_cardex([respaldo])
    return movimiento


# Guarda el saldo observado y las cantidades contadas para conservar una comparacion historica.
def _guardar_conteo(usuario, lineas, observacion):
    cantidades = dict(lineas)
    if len(cantidades) != len(lineas):
        raise ValidationError("Ingresa cada artículo una sola vez por conteo.")

    with transaction.atomic():
        saldos = dict(
            Articulo.objects.select_for_update().filter(pk__in=cantidades)
            .order_by("pk").values_list("pk", "stock_fisico")
        )
        if len(saldos) != len(cantidades):
            raise ValidationError("Uno de los artículos del conteo ya no está disponible.")
        conteo = ConteoInventario.objects.create(usuario=usuario, observacion=observacion)
        detalles = DetalleConteoInventario.objects.bulk_create([
            DetalleConteoInventario(
                conteo=conteo, articulo_id=articulo_id, stock_sistema=saldos[articulo_id],
                stock_fisico=cantidad,
            )
            for articulo_id, cantidad in lineas
        ])
        BitacoraAuditoria.objects.create(
            usuario=usuario, accion="CREAR", entidad="ConteoInventario", id_registro=conteo.pk,
            valor_nuevo={
                "articulos": len(detalles),
                "discrepancias": sum(detalle.diferencia != 0 for detalle in detalles),
            },
            detalle=f"Conteo físico #{conteo.pk} registrado.",
        )
    return conteo, detalles


# Descuenta unidades disponibles y conserva destino y motivo en el historial auditable.
def _guardar_uso_interno(usuario, datos):
    cantidad = datos["cantidad"]
    destino = datos["destino"]
    observaciones = datos["justificacion"]
    justificacion_cardex = f"Destino/Solicitante: {destino} — {observaciones}"
    with transaction.atomic():
        articulo = Articulo.objects.select_for_update().get(pk=datos["articulo_id"].pk)
        stock_anterior = articulo.stock_fisico
        if cantidad > articulo.stock_disponible:
            raise StockInsuficiente("La cantidad supera el stock disponible.")
        articulo.stock_fisico -= cantidad
        articulo.save(update_fields=["stock_fisico"])
        movimiento = MovimientoCardex.objects.create(
            tipo=MovimientoCardex.Tipo.USO_INTERNO,
            articulo=articulo,
            cantidad=cantidad,
            usuario=usuario,
            stock_resultante=articulo.stock_fisico,
            justificacion=justificacion_cardex,
            documento_referencia=destino[:100],
        )
        BitacoraAuditoria.objects.create(
            usuario=usuario,
            accion="CREAR",
            entidad="MovimientoCardex",
            id_registro=movimiento.pk,
            valor_anterior={"stock_fisico": stock_anterior},
            valor_nuevo={
                "tipo": MovimientoCardex.Tipo.USO_INTERNO,
                "articulo_id": articulo.pk,
                "cantidad": cantidad,
                "destino": destino,
                "stock_fisico": articulo.stock_fisico,
            },
            detalle=justificacion_cardex,
        )
        respaldo = documento_cardex(
            movimiento,
            operacion="uso_interno",
            sku=articulo.sku,
            destino=destino,
            documento_referencia=movimiento.documento_referencia,
        )
        encolar_respaldo_cardex([respaldo])
    return movimiento


# Aplica una variacion justificada sin consumir stock comprometido ni destruir el historial.
def _guardar_ajuste(usuario, datos):
    cantidad = datos["cantidad"]
    sentido = datos["sentido"]
    motivo = datos["justificacion"]
    justificacion_cardex = f"[{sentido}] {motivo}"
    with transaction.atomic():
        articulo = Articulo.objects.select_for_update().get(pk=datos["articulo_id"].pk)
        stock_anterior = articulo.stock_fisico
        if sentido == "DISMINUCION":
            if cantidad > articulo.stock_disponible:
                raise StockInsuficiente("La cantidad supera el stock disponible.")
            articulo.stock_fisico -= cantidad
            variacion = -cantidad
        else:
            if stock_anterior + cantidad > MAX_STOCK:
                raise StockInsuficiente("El ajuste supera el stock máximo admitido.")
            articulo.stock_fisico += cantidad
            variacion = cantidad
        articulo.save(update_fields=["stock_fisico"])
        movimiento = MovimientoCardex.objects.create(
            tipo=MovimientoCardex.Tipo.AJUSTE,
            articulo=articulo,
            cantidad=cantidad,
            usuario=usuario,
            stock_resultante=articulo.stock_fisico,
            justificacion=justificacion_cardex,
            conteo_origen=datos.get("conteo_origen"),
            obra=datos.get("obra"),
            proveedor=datos.get("proveedor"),
            costo_unitario=datos.get("costo_unitario", articulo.costo_promedio),
            documento_referencia=datos.get("documento_referencia", ""),
        )
        BitacoraAuditoria.objects.create(
            usuario=usuario,
            accion="CREAR",
            entidad="MovimientoCardex",
            id_registro=movimiento.pk,
            valor_anterior={"stock_fisico": stock_anterior},
            valor_nuevo={
                "tipo": MovimientoCardex.Tipo.AJUSTE,
                "sentido": sentido,
                "articulo_id": articulo.pk,
                "cantidad": cantidad,
                "variacion_stock": variacion,
                "stock_fisico": articulo.stock_fisico,
                "conteo_origen_id": movimiento.conteo_origen_id,
                "movimiento_original_id": datos.get("movimiento_original_id"),
            },
            detalle=justificacion_cardex,
        )
        respaldo = documento_cardex(
            movimiento,
            operacion="ajuste",
            sentido=sentido,
            variacion_stock=variacion,
            sku=articulo.sku,
            conteo_origen_id=movimiento.conteo_origen_id,
            movimiento_original_id=datos.get("movimiento_original_id"),
        )
        encolar_respaldo_cardex([respaldo])
    return movimiento




# Reune indicadores y ultimos movimientos para el panel operativo de bodega.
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


# Define los campos y validaciones que se aceptan en FiltroAuditoria.
class FiltroAuditoria(RangoFechasForm):
    fecha_desde = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    fecha_hasta = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    usuario = forms.CharField(required=False, max_length=150, label="Usuario")
    evento = forms.ChoiceField(required=False, label="Evento")

    # Inicializa FiltroAuditoria con los datos y opciones necesarios para esta instancia.
    def __init__(self, datos):
        super().__init__(datos)
        acciones = BitacoraAuditoria.objects.order_by("accion").values_list("accion", flat=True).distinct()
        self.fields["evento"].choices = [("", "Todos"), *((accion, accion) for accion in acciones)]


# Filtra los eventos de bitacora y permite consultar o exportar sus datos sin modificarlos.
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
