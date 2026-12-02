from decimal import Decimal, ROUND_HALF_UP

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import F, Prefetch, Q, Value
from django.db.models.functions import Concat
from django.http import HttpResponseBadRequest
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.http import require_GET

from apps.empleados.contexto import contexto_operativo
from apps.empleados.decorators import facultad_requerida
from apps.bodega.models import Articulo, MovimientoCardex
from apps.compras.models import DetalleFactura, FacturaCompra
from apps.empleados.roles import permisos_de, puede

from .forms import ReporteCardexForm, ReporteIngresosForm, ReporteEgresosForm, ReporteInventarioForm
from .utils.export_excel import export_workbook
from .utils.export_pdf import export_pdf
_CENT = Decimal("0.01")

_CARDEX_COLUMNAS = (
    "Fecha", "Movimiento", "Artículo", "Obra", "Usuario", "Proveedor",
    "Cantidad", "Saldo", "Stock actual", "Referencia", "Justificación",
)


# Aplica filtros al historial y carga sus relaciones para evitar consultas repetidas por fila.
def _movimientos_cardex(filtros):
    movimientos = MovimientoCardex.objects.select_related(
        "articulo", "obra", "usuario", "proveedor",
    ).order_by("-fecha_hora", "-pk")
    if tipo := filtros.get("tipo"):
        movimientos = movimientos.filter(tipo=tipo)
    if articulo := filtros.get("articulo"):
        movimientos = movimientos.filter(
            Q(articulo__sku__icontains=articulo) | Q(articulo__descripcion__icontains=articulo),
        )
    if obra := filtros.get("obra"):
        movimientos = movimientos.filter(obra__nombre__icontains=obra)
    if usuario := filtros.get("usuario"):
        movimientos = movimientos.alias(
            nombre_usuario=Concat("usuario__first_name", Value(" "), "usuario__last_name"),
        ).filter(Q(usuario__username__icontains=usuario) | Q(nombre_usuario__icontains=usuario))
    if filtros.get("fecha_desde"):
        movimientos = movimientos.filter(fecha_hora__date__gte=filtros["fecha_desde"])
    if filtros.get("fecha_hasta"):
        movimientos = movimientos.filter(fecha_hora__date__lte=filtros["fecha_hasta"])
    return movimientos


# Convierte movimientos a columnas de reporte y muestra las fechas en la zona horaria activa.
def _filas_cardex(movimientos):
    for movimiento in movimientos:
        yield (
            timezone.localtime(movimiento.fecha_hora).strftime("%d/%m/%Y %H:%M"),
            movimiento.get_tipo_display(), str(movimiento.articulo),
            movimiento.obra.nombre if movimiento.obra else "",
            movimiento.usuario.get_full_name() or movimiento.usuario.get_username(),
            str(movimiento.proveedor) if movimiento.proveedor else "",
            movimiento.cantidad, movimiento.stock_resultante, movimiento.articulo.stock_fisico,
            movimiento.documento_referencia, movimiento.justificacion or "",
        )


# Centraliza filtros y calculos para que pantallas y exportaciones usen los mismos resultados.
class _ReportQueryService:
    # Inicializa _ReportQueryService con los datos y opciones necesarios para esta instancia.
    def __init__(self, request):
        self.request = request
        self.params = request.GET
        self.filters = {}
        self.ver_costos = (
            bool(getattr(request, "user", None) and request.user.is_authenticated)
            and permisos_de(request.user)["ver_costos"]
        )

    # Valida el formulario de filtros y selecciona la consulta segun el tipo de reporte.
    def _get(self, report_type, form):
        bound = form(self.params)
        valid = bound.is_valid()
        cleaned = bound.cleaned_data if valid else {}
        if report_type == "ingresos":
            return self._ingresos(cleaned, bound, valid)
        if report_type == "egresos":
            return self._egresos(cleaned, bound, valid)
        return self._inventario(cleaned, bound, valid)

    # Prepara las etiquetas de filtros de compras que se muestran tambien en los archivos exportados.
    def _filters_ingresos(self, cleaned):
        return {
            "fecha_desde": cleaned.get("fecha_desde"),
            "fecha_hasta": cleaned.get("fecha_hasta"),
            "proveedor": cleaned.get("proveedor"),
            "articulo": cleaned.get("articulo", "").strip(),
            "tipo_documento": cleaned.get("tipo_documento"),
            "estado": cleaned.get("estado"),
        }

    # Prepara las etiquetas de filtros de salida para mantener contexto en pantalla y exportaciones.
    def _filters_egresos(self, cleaned):
        return {
            "fecha_desde": cleaned.get("fecha_desde"),
            "fecha_hasta": cleaned.get("fecha_hasta"),
            "tipo": cleaned.get("tipo"),
            "obra": cleaned.get("obra", "").strip(),
            "proveedor": cleaned.get("proveedor"),
            "articulo": cleaned.get("articulo", "").strip(),
        }

    # Describe los filtros aplicados a la consulta de existencias y valorizacion.
    def _filters_inventario(self, cleaned):
        return {
            "categoria": cleaned.get("categoria"),
            "estado_stock": cleaned.get("estado_stock"),
            "q": cleaned.get("q", "").strip(),
        }

    # Construye filas y totales de documentos de compra respetando sus estados e importes registrados.
    def _ingresos(self, cleaned, form, valid):
        if not valid:
            return {
                "queryset": None,
                "rows": [],
                "totals": {"cantidad": 0, "neto": Decimal("0.00"),
                           "iva": Decimal("0.00"), "total": Decimal("0.00")},
                "filters": {},
                "form": form,
                "valid": False,
                "title": "Reporte de ingresos",
            }
        filters = self._filters_ingresos(cleaned) if valid else {}
        self.filters = filters
        rows = []
        tipo = (filters or {}).get("tipo_documento")
        estado = (filters or {}).get("estado")

        if tipo != "AJUSTE":
            qs = FacturaCompra.objects.select_related(
                "proveedor", "usuario_registro", "documento_origen",
            ).prefetch_related(
                Prefetch(
                    "detalles",
                    queryset=DetalleFactura.objects.select_related("articulo", "articulo__categoria").order_by("pk"),
                )
            ).order_by("-fecha_emision", "-pk")

            if filters.get("fecha_desde"):
                qs = qs.filter(fecha_emision__gte=filters["fecha_desde"])
            if filters.get("fecha_hasta"):
                qs = qs.filter(fecha_emision__lte=filters["fecha_hasta"])
            if filters.get("proveedor"):
                qs = qs.filter(proveedor=filters["proveedor"])
            if tipo:
                qs = qs.filter(tipo_documento=tipo)
            if estado:
                qs = qs.filter(estado_ingreso=estado)
            search = filters.get("articulo")
            if search:
                qs = qs.filter(
                    Q(detalles__articulo__sku__icontains=search)
                    | Q(detalles__articulo__descripcion__icontains=search)
                ).distinct()

            for factura in qs:
                detalles = list(factura.detalles.all())
                netos_linea = []
                for detalle in detalles:
                    neto = detalle.neto_linea_final
                    if neto is None:
                        neto = detalle.cantidad * detalle.costo_unitario_neto_final
                    netos_linea.append(neto.quantize(_CENT, rounding=ROUND_HALF_UP))
                ivas_linea = (
                    FacturaCompra._prorratear_importe(factura.iva, netos_linea)
                    if factura.subtotal_neto else [Decimal("0.00") for _ in detalles]
                )
                for detalle, neto, iva in zip(detalles, netos_linea, ivas_linea):
                    signed_quantity = detalle.cantidad
                    if factura.tipo_documento == FacturaCompra.TipoDocumento.NOTA_CREDITO:
                        signed_quantity = -detalle.cantidad
                        neto = -neto
                        iva = -iva
                    rows.append({
                        "fecha": factura.fecha_emision,
                        "tipo": factura.get_tipo_documento_display(),
                        "folio": factura.folio,
                        "proveedor": factura.proveedor.razon_social,
                        "articulo": f"{detalle.articulo.sku} - {detalle.articulo.descripcion}",
                        "cantidad": signed_quantity,
                        "costo": detalle.costo_unitario_neto_final,
                        "neto": neto,
                        "iva": iva,
                        "total": neto + iva,
                        "usuario": factura.usuario_registro.get_full_name() or factura.usuario_registro.get_username(),
                        "estado": factura.estado_ingreso,
                    })

        if tipo in ("", "AJUSTE", None):
            if not estado or estado == "CONFIRMADO":
                qs = MovimientoCardex.objects.select_related(
                    "articulo", "articulo__categoria", "usuario", "obra", "proveedor",
                ).filter(tipo=MovimientoCardex.Tipo.AJUSTE).order_by("-fecha_hora", "-pk")
                if filters.get("fecha_desde"):
                    qs = qs.filter(fecha_hora__date__gte=filters["fecha_desde"])
                if filters.get("fecha_hasta"):
                    qs = qs.filter(fecha_hora__date__lte=filters["fecha_hasta"])
                if filters.get("proveedor"):
                    qs = qs.filter(proveedor=filters["proveedor"])
                search = filters.get("articulo")
                if search:
                    qs = qs.filter(
                        Q(articulo__sku__icontains=search)
                        | Q(articulo__descripcion__icontains=search)
                    )
                for movimiento in qs:
                    rows.append({
                        "fecha": movimiento.fecha_hora,
                        "tipo": "Ajuste",
                        "folio": movimiento.documento_referencia or f"AJ-{movimiento.pk}",
                        "proveedor": movimiento.proveedor.razon_social if movimiento.proveedor else "—",
                        "articulo": f"{movimiento.articulo.sku} - {movimiento.articulo.descripcion}",
                        "cantidad": movimiento.cantidad,
                        "costo": Decimal("0.00"),
                        "neto": Decimal("0.00"),
                        "iva": Decimal("0.00"),
                        "total": Decimal("0.00"),
                        "usuario": movimiento.usuario.get_full_name() or movimiento.usuario.get_username(),
                        "estado": "CONFIRMADO",
                    })

        total_units = sum((row["cantidad"] for row in rows), 0)
        totals = {
            "cantidad": total_units,
            "neto": sum((row["neto"] for row in rows), Decimal("0.00")).quantize(_CENT),
            "iva": sum((row["iva"] for row in rows), Decimal("0.00")).quantize(_CENT),
            "total": sum((row["total"] for row in rows), Decimal("0.00")).quantize(_CENT),
        }
        return {
            "queryset": None,
            "rows": rows,
            "totals": totals,
            "filters": filters,
            "form": form,
            "valid": valid,
            "title": "Reporte de ingresos",
        }

    # Consulta salidas de Cardex y conserva los filtros de obra, articulo y tipo de movimiento.
    def _egresos(self, cleaned, form, valid):
        if not valid:
            return {
                "queryset": None,
                "rows": [],
                "totals": {"por_tipo": {}, "general": 0},
                "filters": {},
                "form": form,
                "valid": False,
                "title": "Reporte de egresos",
            }
        filters = self._filters_egresos(cleaned) if valid else {}
        self.filters = filters
        qs = MovimientoCardex.objects.select_related(
            "articulo", "articulo__categoria", "usuario", "obra", "proveedor",
        ).filter(
            tipo__in=(
                MovimientoCardex.Tipo.DESPACHO,
                MovimientoCardex.Tipo.MERMA,
                MovimientoCardex.Tipo.DEVOLUCION,
                MovimientoCardex.Tipo.REVERSA,
                MovimientoCardex.Tipo.USO_INTERNO,
            )
        ).order_by("-fecha_hora", "-pk")
        if filters.get("fecha_desde"):
            qs = qs.filter(fecha_hora__date__gte=filters["fecha_desde"])
        if filters.get("fecha_hasta"):
            qs = qs.filter(fecha_hora__date__lte=filters["fecha_hasta"])
        if filters.get("tipo"):
            qs = qs.filter(tipo=filters["tipo"])
        if filters.get("obra"):
            qs = qs.filter(obra__nombre__icontains=filters["obra"])
        if filters.get("proveedor"):
            qs = qs.filter(proveedor=filters["proveedor"])
        search = filters.get("articulo")
        if search:
            qs = qs.filter(
                Q(articulo__sku__icontains=search)
                | Q(articulo__descripcion__icontains=search)
            )

        rows = []
        totals_by_type = {}
        for movimiento in qs:
            destination = (
                movimiento.obra.nombre if movimiento.obra
                else movimiento.proveedor.razon_social if movimiento.proveedor
                else "—"
            )
            rows.append({
                "fecha": movimiento.fecha_hora,
                "tipo": movimiento.tipo,
                "tipo_display": movimiento.get_tipo_display(),
                "articulo": f"{movimiento.articulo.sku} - {movimiento.articulo.descripcion}",
                "cantidad": movimiento.cantidad,
                "destino": destination,
                "usuario": movimiento.usuario.get_full_name() or movimiento.usuario.get_username(),
                "referencia": movimiento.documento_referencia,
                "justificacion": movimiento.justificacion or "—",
                "saldo": movimiento.stock_resultante,
            })
            totals_by_type[movimiento.tipo] = totals_by_type.get(movimiento.tipo, 0) + movimiento.cantidad

        totals = {
            "por_tipo": totals_by_type,
            "general": sum(totals_by_type.values()),
        }
        return {
            "queryset": qs,
            "rows": rows,
            "totals": totals,
            "filters": filters,
            "form": form,
            "valid": valid,
            "title": "Reporte de egresos",
        }

    # Calcula existencias y valorizacion; las vistas y exportaciones restringen la exposicion de costos.
    def _inventario(self, cleaned, form, valid):
        if not valid:
            return {
                "queryset": None,
                "rows": [],
                "totals": {"articulos": 0, "unidades": 0, "valorizacion": Decimal("0.00")},
                "filters": {},
                "form": form,
                "valid": False,
                "title": "Reporte de inventario",
            }
        filters = self._filters_inventario(cleaned) if valid else {}
        self.filters = filters
        qs = Articulo.objects.select_related("categoria").order_by("sku")
        if filters.get("categoria"):
            qs = qs.filter(categoria=filters["categoria"])
        search = filters.get("q")
        if search:
            qs = qs.filter(
                Q(sku__icontains=search)
                | Q(descripcion__icontains=search)
            )

        estado = filters.get("estado_stock")
        if estado == "sin_stock":
            qs = qs.filter(stock_fisico=0)
        elif estado == "critico":
            qs = qs.filter(stock_fisico__gt=0, stock_fisico__lte=F("stock_critico"))
        elif estado == "bajo":
            qs = qs.filter(
                stock_fisico__gt=F("stock_critico"),
                stock_fisico__lte=F("stock_minimo"),
            )
        elif estado == "normal":
            qs = qs.filter(stock_fisico__gt=F("stock_minimo"))

        rows = []
        valuation = Decimal("0.00")
        unit_count = 0
        for articulo in qs:
            if articulo.stock_fisico == 0:
                estado_label = "sin_stock"
                estado_display = "Sin stock"
            elif articulo.es_stock_critico:
                estado_label = "critico"
                estado_display = "Crítico"
            elif articulo.es_stock_bajo:
                estado_label = "bajo"
                estado_display = "Bajo"
            else:
                estado_label = "normal"
                estado_display = "Normal"
            # Los articulos antiguos pueden carecer de PMP; se usan costos de respaldo para valorizar.
            price = (
                articulo.costo_promedio
                or articulo.ultimo_costo_compra
                or articulo.precio_lista
                or Decimal("0.00")
            )
            value = (Decimal(articulo.stock_fisico) * price).quantize(_CENT)
            rows.append({
                "sku": articulo.sku,
                "articulo": articulo.descripcion,
                "categoria": articulo.categoria.nombre,
                "ubicacion": articulo.ubicacion_fisica or "—",
                "stock": articulo.stock_fisico,
                "stock_minimo": articulo.stock_minimo,
                "stock_critico": articulo.stock_critico,
                "estado": estado_label,
                "estado_display": estado_display,
                "precio": price,
                "valorizacion": value,
            })
            unit_count += articulo.stock_fisico
            valuation += value

        totals = {
            "articulos": len(rows),
            "unidades": unit_count,
            "valorizacion": valuation.quantize(_CENT),
        }
        return {
            "queryset": qs,
            "rows": rows,
            "totals": totals,
            "filters": filters,
            "form": form,
            "valid": valid,
            "title": "Reporte de inventario",
        }


TIPOS_DE_REPORTE = (
    ("ingresos", "Ingresos", "fa-arrow-down", "Recepciones de materiales, documentos de compra y proveedores."),
    ("egresos", "Egresos", "fa-arrow-up", "Salidas de bodega por despacho, merma o devolución."),
    ("inventario", "Inventario", "fa-boxes-stacked", "Existencias, niveles de stock y artículos por categoría."),
    ("cardex", "Cardex", "fa-clipboard-list", "Historial de movimientos y saldo de cada artículo."),
)


# Deniega el reporte si el usuario no tiene la facultad requerida para sus datos.
def _authorize(request, report):
    if not puede(request.user, f"reporte_{report}"):
        raise PermissionDenied("Tu rol no tiene permiso para este reporte.")


# Construye las opciones de reportes disponibles segun las facultades del usuario.
def _navigation_context(request):
    context = contexto_operativo(request.user)
    modulo = context["modulos_operativos"].get("reportes")
    if modulo is None:
        raise PermissionDenied("Tu rol no tiene permiso para consultar reportes.")
    context.update(
        modulo_actual=modulo,
        titulo_panel="Reportes",
        opciones_reportes=[
            (tipo, etiqueta, f"reportes:{tipo}", icono, descripcion)
            for tipo, etiqueta, icono, descripcion in TIPOS_DE_REPORTE
            if context["perm"][f"reporte_{tipo}"]
        ],
    )
    return context


# Presenta la seleccion de reportes que el usuario tiene autorizados.
@login_required
def inicio(request):
    return render(request, "reportes/inicio.html", _navigation_context(request))


# Presenta el reporte de cardex usando los filtros validados y permisos del usuario.
@facultad_requerida("reporte_cardex")
@require_GET
def reporte_cardex(request, formato=None):
    formulario = ReporteCardexForm(request.GET)
    valido = formulario.is_valid()
    filtros = formulario.cleaned_data if valido else {}
    with timezone.override("America/Santiago"):
        movimientos = _movimientos_cardex(filtros)
        if formato:
            if not valido:
                return HttpResponseBadRequest("Corrige los filtros del Cardex antes de exportar.")
            filas = list(_filas_cardex(movimientos.iterator()))
            if formato == "xlsx":
                return export_workbook("Cardex de materiales", _CARDEX_COLUMNAS, filas, None, filtros, "cardex.xlsx")
            return export_pdf("Cardex de materiales", request.user, _CARDEX_COLUMNAS, filas, None, filtros, "cardex.pdf")

        pagina = Paginator(movimientos if valido else movimientos.none(), 30).get_page(request.GET.get("pagina"))
        filas = list(_filas_cardex(pagina.object_list))
    contexto = _navigation_context(request)
    contexto.update(
        titulo_panel="Cardex de materiales", report_type="cardex", formulario=formulario,
        pagina=pagina, filas=filas, filas_movimientos=list(zip(filas, pagina.object_list)), columnas=_CARDEX_COLUMNAS, filtros_validos=valido,
    )
    return render(request, "reportes/reporte_cardex.html", contexto)


# Combina filtros, filas y totales del reporte con los datos de navegacion.
def _report_context(request, report, form_class, title):
    context = _navigation_context(request)
    if not context["perm"][f"reporte_{report}"]:
        raise PermissionDenied("Tu rol no tiene permiso para este reporte.")
    service = _ReportQueryService(request)
    result = service._get(report, form_class)
    context.update(
        reporte=result,
        report_type=report,
        titulo_panel=title,
        ver_costos=service.ver_costos,
    )
    return context, service


# Presenta el reporte de ingresos usando los filtros validados y permisos del usuario.
@login_required
def reporte_ingresos(request):
    context, _ = _report_context(
        request, "ingresos", ReporteIngresosForm, "Reporte de ingresos"
    )
    return render(request, "reportes/reporte_ingresos.html", context)


# Presenta el reporte de egresos usando los filtros validados y permisos del usuario.
@login_required
def reporte_egresos(request):
    context, _ = _report_context(
        request, "egresos", ReporteEgresosForm, "Reporte de egresos"
    )
    return render(request, "reportes/reporte_egresos.html", context)


# Presenta el reporte de inventario usando los filtros validados y permisos del usuario.
@login_required
def reporte_inventario(request):
    context, _ = _report_context(
        request, "inventario", ReporteInventarioForm, "Reporte de inventario"
    )
    return render(request, "reportes/reporte_inventario.html", context)


# Exporta ingresos excel conservando filtros y permisos de la consulta.
@login_required
def exportar_ingresos_excel(request):
    _authorize(request, "ingresos")
    service = _ReportQueryService(request)
    result = service._get("ingresos", ReporteIngresosForm)
    headers = ["Fecha", "Tipo Doc.", "Folio/Ref.", "Proveedor", "Artículo",
               "Cantidad", "Usuario", "Estado"]
    row_builder = lambda row: [
        row["fecha"], row["tipo"], row["folio"], row["proveedor"], row["articulo"],
        row["cantidad"], row["usuario"], row["estado"],
    ]
    totals = ["", "", "", "", "TOTAL", result["totals"]["cantidad"], "", ""]
    if service.ver_costos:
        headers[5:5] = []
        headers = ["Fecha", "Tipo Doc.", "Folio/Ref.", "Proveedor", "Artículo",
                   "Cantidad", "Costo Unitario", "Total Neto", "IVA", "Total", "Usuario", "Estado"]
        row_builder = lambda row: [
            row["fecha"], row["tipo"], row["folio"], row["proveedor"], row["articulo"],
            row["cantidad"], row["costo"], row["neto"], row["iva"], row["total"],
            row["usuario"], row["estado"],
        ]
        totals = ["", "", "", "", "TOTAL", result["totals"]["cantidad"],
                  "", result["totals"]["neto"], result["totals"]["iva"],
                  result["totals"]["total"], "", ""]
    return export_workbook(
        "Reporte de ingresos", headers,
        [row_builder(row) for row in result["rows"]],
        totals, result["filters"], "reporte-ingresos.xlsx", service.ver_costos,
    )


# Exporta ingresos pdf conservando filtros y permisos de la consulta.
@login_required
def exportar_ingresos_pdf(request):
    _authorize(request, "ingresos")
    service = _ReportQueryService(request)
    result = service._get("ingresos", ReporteIngresosForm)
    headers = ["Fecha", "Tipo", "Folio/Ref.", "Proveedor", "Artículo",
               "Cantidad", "Usuario", "Estado"]
    rows = [[row["fecha"], row["tipo"], row["folio"], row["proveedor"], row["articulo"],
             row["cantidad"], row["usuario"], row["estado"]] for row in result["rows"]]
    totals = ["", "", "", "", "TOTAL", result["totals"]["cantidad"], "", ""]
    if service.ver_costos:
        headers = ["Fecha", "Tipo", "Folio/Ref.", "Proveedor", "Artículo",
                   "Cantidad", "Costo", "Neto", "IVA", "Total", "Usuario", "Estado"]
        rows = [[row["fecha"], row["tipo"], row["folio"], row["proveedor"], row["articulo"],
                 row["cantidad"], row["costo"], row["neto"], row["iva"], row["total"],
                 row["usuario"], row["estado"]] for row in result["rows"]]
        totals = ["", "", "", "", "TOTAL", result["totals"]["cantidad"],
                  "", result["totals"]["neto"], result["totals"]["iva"],
                  result["totals"]["total"], "", ""]
    return export_pdf(
        "Reporte de ingresos", request.user, headers, rows, totals,
        result["filters"], "reporte-ingresos.pdf",
    )


# Exporta egresos excel conservando filtros y permisos de la consulta.
@login_required
def exportar_egresos_excel(request):
    _authorize(request, "egresos")
    service = _ReportQueryService(request)
    result = service._get("egresos", ReporteEgresosForm)
    headers = ["Fecha", "Tipo", "Artículo", "Cantidad", "Obra / Proveedor",
               "Usuario", "Justificación / Ref.", "Saldo"]
    rows = [[row["fecha"], row["tipo_display"], row["articulo"], row["cantidad"],
             row["destino"], row["usuario"],
             row["justificacion"] if not row["referencia"] else f"{row['justificacion']} / {row['referencia']}",
             row["saldo"]] for row in result["rows"]]
    totals = ["", "", "TOTAL GENERAL", result["totals"]["general"], "", "", "", ""]
    return export_workbook(
        "Reporte de egresos", headers, rows, totals, result["filters"],
        "reporte-egresos.xlsx", True,
    )


# Exporta egresos pdf conservando filtros y permisos de la consulta.
@login_required
def exportar_egresos_pdf(request):
    _authorize(request, "egresos")
    service = _ReportQueryService(request)
    result = service._get("egresos", ReporteEgresosForm)
    headers = ["Fecha", "Tipo", "Artículo", "Cantidad", "Obra / Proveedor",
               "Usuario", "Justificación / Ref.", "Saldo"]
    rows = [[row["fecha"], row["tipo_display"], row["articulo"], row["cantidad"],
             row["destino"], row["usuario"],
             row["justificacion"] if not row["referencia"] else f"{row['justificacion']} / {row['referencia']}",
             row["saldo"]] for row in result["rows"]]
    totals = ["", "", "TOTAL GENERAL", result["totals"]["general"], "", "", "", ""]
    return export_pdf(
        "Reporte de egresos", request.user, headers, rows, totals,
        result["filters"], "reporte-egresos.pdf",
    )


# Exporta inventario excel conservando filtros y permisos de la consulta.
@login_required
def exportar_inventario_excel(request):
    _authorize(request, "inventario")
    service = _ReportQueryService(request)
    result = service._get("inventario", ReporteInventarioForm)
    headers = ["SKU", "Artículo", "Categoría", "Ubicación", "Stock Actual",
               "Stock Mínimo", "Stock Crítico", "Estado"]
    rows = [[row["sku"], row["articulo"], row["categoria"], row["ubicacion"],
             row["stock"], row["stock_minimo"], row["stock_critico"], row["estado_display"]]
            for row in result["rows"]]
    totals = ["", "", "", "TOTAL", result["totals"]["unidades"], "", "", ""]
    if service.ver_costos:
        headers += ["Costo unitario valorizado", "Valorización PMP"]
        rows = [[row["sku"], row["articulo"], row["categoria"], row["ubicacion"],
                 row["stock"], row["stock_minimo"], row["stock_critico"], row["estado_display"],
                 row["precio"], row["valorizacion"]] for row in result["rows"]]
        totals = ["", "", "", "TOTAL", result["totals"]["unidades"], "", "",
                  "", "", result["totals"]["valorizacion"]]
    return export_workbook(
        "Reporte de inventario", headers, rows, totals, result["filters"],
        "reporte-inventario.xlsx", service.ver_costos,
    )


# Exporta inventario pdf conservando filtros y permisos de la consulta.
@login_required
def exportar_inventario_pdf(request):
    _authorize(request, "inventario")
    service = _ReportQueryService(request)
    result = service._get("inventario", ReporteInventarioForm)
    headers = ["SKU", "Artículo", "Categoría", "Ubicación", "Stock", "Mínimo", "Crítico", "Estado"]
    rows = [[row["sku"], row["articulo"], row["categoria"], row["ubicacion"],
             row["stock"], row["stock_minimo"], row["stock_critico"], row["estado_display"]]
            for row in result["rows"]]
    totals = ["", "", "", "TOTAL", result["totals"]["unidades"], "", "", ""]
    if service.ver_costos:
        headers += ["Costo unitario valorizado", "Valorización PMP"]
        rows = [[row["sku"], row["articulo"], row["categoria"], row["ubicacion"],
                 row["stock"], row["stock_minimo"], row["stock_critico"], row["estado_display"],
                 row["precio"], row["valorizacion"]] for row in result["rows"]]
        totals = ["", "", "", "TOTAL", result["totals"]["unidades"], "", "",
                  "", "", result["totals"]["valorizacion"]]
    return export_pdf(
        "Reporte de inventario", request.user, headers, rows, totals,
        result["filters"], "reporte-inventario.pdf",
    )
