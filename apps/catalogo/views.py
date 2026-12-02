import logging

from django.contrib import messages
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.db.models.deletion import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render
from django.http import JsonResponse
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST
from pymongo.errors import PyMongoError

from apps.bodega.models import Articulo, BitacoraAuditoria, Categoria, MovimientoCardex
from apps.empleados.contexto import contexto_operativo
from apps.catalogo.consultas import filtrar_insumos
from apps.catalogo.especificaciones import guardar_especificaciones, obtener_especificaciones
from apps.catalogo.forms import ArticuloCatalogoForm, ArticuloForm
from apps.compras.views import ultimas_compras
from apps.empleados.decorators import facultad_requerida
from apps.despachos.models import Despacho


logger = logging.getLogger(__name__)


# Recupera la ficha documental y controla la indisponibilidad de MongoDB en la pantalla.
def _leer_especificaciones(articulo):
    try:
        documento = obtener_especificaciones(articulo.pk)
    except (PyMongoError, ValueError):
        logger.warning(
            "No se pudieron consultar las especificaciones en MongoDB para el artículo %s.",
            articulo.pk,
            exc_info=True,
        )
        return None, True
    if isinstance(documento, dict):
        caracteristicas = documento.get("caracteristicas")
        if isinstance(caracteristicas, dict) and caracteristicas:
            return caracteristicas, False
    return None, False


# Combina la navegacion del usuario con el titulo de la pantalla del catalogo.
def contexto_catalogo(usuario, titulo="Catálogo de insumos"):
    contexto = contexto_operativo(usuario)
    contexto.update(modulo_actual=contexto["modulos_operativos"]["catalogo"], titulo_panel=titulo)
    return contexto


def datos_articulo(articulo):
    # Serializa los datos relacionales del insumo para la auditoría.
    return {
        "sku": articulo.sku,
        "codigo_barras": articulo.codigo_barras,
        "descripcion": articulo.descripcion,
        "categoria": articulo.categoria_id,
        "unidad_medida": articulo.unidad_medida,
        "ubicacion_fisica": articulo.ubicacion_fisica,
        "numero_bodega": articulo.numero_bodega,
        "sector_bodega": articulo.sector_bodega,
        "stock_fisico": articulo.stock_fisico,
        "stock_comprometido": articulo.stock_comprometido,
        "stock_disponible": articulo.stock_disponible,
        "stock_minimo": articulo.stock_minimo,
        "stock_critico": articulo.stock_critico,
    }


# Completa el guardado documental y comunica si la ficha tecnica necesita un reintento.
def _finalizar_guardado_catalogo(request, articulo, datos, mensaje):
    try:
        if datos:
            identificador = guardar_especificaciones(articulo.pk, datos)
            Articulo.objects.filter(pk=articulo.pk).update(
                mongodb_especificaciones_id=str(identificador)
            )
    except PyMongoError:
        messages.warning(
            request,
            "El insumo se guardó. La ficha técnica quedó pendiente. "
            "Vuelve a ingresar las especificaciones para reintentar.",
        )
        return redirect("catalogo_editar", pk=articulo.pk)

    messages.success(request, mensaje)
    return redirect("catalogo_listar")


# Consulta el catalogo aplicando filtros y paginacion para limitar los resultados visibles.
@facultad_requerida("ver_catalogo")
def catalogo_listar(request):
    busqueda = request.GET.get("q", "").strip()
    categoria_id = request.GET.get("categoria", "").strip()
    mostrar_inactivos = request.GET.get("incluir_inactivos") == "1"
    articulos = filtrar_insumos(
        busqueda, categoria_id, incluir_inactivos=mostrar_inactivos,
    )
    contexto = contexto_catalogo(request.user)
    return render(request, "catalogo/catalogo.html", {
        **contexto,
        "articulos": articulos,
        "categorias": Categoria.objects.order_by("nombre"),
        "q": busqueda,
        "categoria_seleccionada": categoria_id,
        "mostrar_inactivos": mostrar_inactivos,
        "mostrar_cardex": "auditoria" in contexto["modulos_operativos"],
    })


# Devuelve coincidencias breves para el buscador sin exponer costos a roles no autorizados.
@facultad_requerida("ver_catalogo")
@require_GET
def catalogo_autocompletar(request):
    consulta = request.GET.get("q", "").strip()
    if not consulta:
        return JsonResponse({"results": []})

    es_codigo_numerico = all(
        caracter.isdigit() or caracter in " -."
        for caracter in consulta
    )
    digitos = "".join(caracter for caracter in consulta if caracter.isdigit())
    codigos = {digitos} if es_codigo_numerico and digitos else set()
    if len(digitos) == 12:
        codigos.add(f"0{digitos}")
    elif len(digitos) == 13 and digitos.startswith("0"):
        codigos.add(digitos[1:])

    articulos = Articulo.objects.filter(
        activo=True,
    ).filter(
        Q(sku__icontains=consulta)
        | Q(descripcion__icontains=consulta)
        | Q(codigo_barras__icontains=consulta)
        | Q(codigo_barras__in=codigos)
    ).order_by("sku").only(
        "pk", "sku", "codigo_barras", "descripcion", "unidad_medida",
        "stock_fisico", "stock_comprometido",
    )[:10]
    return JsonResponse({
        "results": [
            {
                "id": articulo.pk,
                "sku": articulo.sku,
                "codigo_barras": articulo.codigo_barras or "",
                "descripcion": articulo.descripcion,
                "unidad_medida": articulo.unidad_medida,
                "stock_fisico": articulo.stock_fisico,
                "stock_comprometido": articulo.stock_comprometido,
                "stock_disponible": articulo.stock_disponible,
                "url": reverse("articulo_detalle", args=[articulo.pk]),
            }
            for articulo in articulos
        ]
    })


@facultad_requerida("ingresar_articulo")
def articulo_crear(request):
    # Alta usada desde el panel de bodega, con ingreso de stock inicial.
    form = ArticuloForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                articulo = form.save()
                BitacoraAuditoria.objects.create(
                    usuario=request.user, accion="CREAR", entidad="Articulo",
                    id_registro=articulo.pk, valor_anterior=None,
                    valor_nuevo=datos_articulo(articulo),
                    detalle="Creación de artículo.",
                )
        except IntegrityError:
            form.add_error(None, "No se pudo guardar. Revisa SKU y código de barras.")
        else:
            messages.success(request, "Insumo creado correctamente.")
            return redirect("bodega_web")
    return render(request, "catalogo/articulo_form.html", {
        **contexto_catalogo(request.user, "Ingresar insumo"), "form": form,
    })


# Crea la ficha del insumo con auditoria y coordina el guardado de sus especificaciones.
@facultad_requerida("ingresar_articulo")
def catalogo_crear(request):
    contexto = contexto_catalogo(request.user, "Ingresar insumo")
    form = ArticuloCatalogoForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                articulo = form.save()
                BitacoraAuditoria.objects.create(
                    usuario=request.user, accion="CREAR", entidad="Articulo",
                    id_registro=articulo.pk, valor_anterior=None,
                    valor_nuevo=datos_articulo(articulo),
                    detalle="Creación desde el catálogo.",
                )
        except IntegrityError:
            form.add_error(None, "No se pudo guardar. Revisa SKU y código de barras.")
        else:
            return _finalizar_guardado_catalogo(
                request, articulo, form.cleaned_data.get("especificaciones"),
                "Insumo creado correctamente.",
            )
    return render(request, "catalogo/catalogo.html", {
        **contexto, "form": form,
        "alta_articulo": True,
    })


# Lee el articulo bajo bloqueo para no sobrescribir cambios de inventario concurrentes.
@facultad_requerida("editar_articulo")
def catalogo_editar(request, pk):
    contexto = contexto_catalogo(request.user, "Editar insumo")
    especificaciones_error = False
    if request.method == "POST":
        form = None
        try:
            with transaction.atomic():
                # Lee el stock y el valor anterior con el mismo bloqueo que usa el despacho.
                articulo = get_object_or_404(
                    Articulo.objects.select_for_update(), pk=pk,
                )
                anterior = datos_articulo(articulo)
                form = ArticuloCatalogoForm(request.POST, instance=articulo)
                if form.is_valid():
                    articulo = form.save()
                    BitacoraAuditoria.objects.create(
                        usuario=request.user, accion="EDITAR", entidad="Articulo",
                        id_registro=articulo.pk, valor_anterior=anterior,
                        valor_nuevo=datos_articulo(articulo),
                        detalle="Actualización desde el catálogo.",
                    )
        except IntegrityError:
            if form is None:
                raise
            form.add_error(None, "No se pudo guardar. Revisa SKU y código de barras.")
        else:
            if form.is_valid():
                return _finalizar_guardado_catalogo(
                    request, articulo, form.cleaned_data.get("especificaciones"),
                    "Insumo actualizado correctamente.",
                )
    else:
        articulo = get_object_or_404(Articulo, pk=pk)
        especificaciones, especificaciones_error = _leer_especificaciones(articulo)
        initial = {"especificaciones": especificaciones} if especificaciones else None
        form = ArticuloCatalogoForm(instance=articulo, initial=initial)
    return render(request, "catalogo/catalogo.html", {
        **contexto, "form": form,
        "especificaciones_no_disponibles": especificaciones_error,
    })


# Impide borrar insumos que tengan existencias o historial operativo asociado.
@facultad_requerida("eliminar_articulo")
def catalogo_eliminar(request, pk):
    articulo = get_object_or_404(Articulo, pk=pk)
    if request.method == "POST":
        try:
            with transaction.atomic():
                articulo = get_object_or_404(
                    Articulo.objects.select_for_update(), pk=pk
                )
                if Despacho.objects.filter(articulo=articulo).exists():
                    messages.error(request, "No se puede eliminar: el insumo tiene despachos.")
                    return redirect("catalogo_listar")
                if MovimientoCardex.objects.filter(articulo=articulo).exists():
                    messages.error(request, "No se puede eliminar: el insumo tiene movimientos en el Cardex.")
                    return redirect("catalogo_listar")
                if articulo.stock_fisico != 0:
                    messages.error(request, "No se puede eliminar un insumo con stock físico.")
                    return redirect("catalogo_listar")
                with connection.cursor() as cursor:
                    tablas = connection.introspection.table_names(cursor=cursor)
                    if "bodega_detallefactura" in tablas:
                        cursor.execute(
                            "SELECT EXISTS (SELECT 1 FROM bodega_detallefactura WHERE articulo_id = %s)",
                            [articulo.pk],
                        )
                        if cursor.fetchone()[0]:
                            messages.error(request, "No se puede eliminar: el insumo tiene compras.")
                            return redirect("catalogo_listar")
                articulo_id = articulo.pk
                anterior = datos_articulo(articulo)
                articulo.delete()
                BitacoraAuditoria.objects.create(
                    usuario=request.user, accion="ELIMINAR", entidad="Articulo",
                    id_registro=articulo_id, valor_anterior=anterior,
                    valor_nuevo=None, detalle="Eliminación de insumo sin movimientos.",
                )
        except ProtectedError:
            messages.error(request, "No se puede eliminar: tiene registros asociados.")
        except IntegrityError as error:
            causa = error.__cause__
            codigo = getattr(causa, "pgcode", None) or getattr(causa, "sqlstate", None)
            if codigo != "23503":
                raise
            messages.error(request, "Existen relaciones que impiden eliminar el insumo.")
        else:
            messages.success(request, "Insumo eliminado correctamente.")
        return redirect("catalogo_listar")
    return render(request, "catalogo/catalogo.html", {
        **contexto_catalogo(request.user, "Eliminar insumo"), "articulo": articulo,
    })


# Activa o desactiva el articulo conservando sus movimientos y registrando el cambio.
@facultad_requerida("eliminar_articulo")
@require_POST
def catalogo_cambiar_estado(request, pk):
    estado_solicitado = request.POST.get("activo")
    if estado_solicitado not in {"0", "1"}:
        messages.error(request, "Selecciona un estado válido para el artículo.")
        return redirect("catalogo_listar")

    nuevo_estado = estado_solicitado == "1"
    with transaction.atomic():
        articulo = get_object_or_404(
            Articulo.objects.select_for_update(), pk=pk,
        )
        estado_anterior = articulo.activo
        if estado_anterior != nuevo_estado:
            articulo.activo = nuevo_estado
            articulo.save(update_fields=["activo"])
            BitacoraAuditoria.objects.create(
                usuario=request.user,
                accion="ACTIVAR" if nuevo_estado else "DESACTIVAR",
                entidad="Articulo", id_registro=articulo.pk,
                valor_anterior={"activo": estado_anterior},
                valor_nuevo={"activo": nuevo_estado},
                detalle="Cambio de estado operativo del artículo.",
            )
    messages.success(
        request,
        "Artículo reactivado." if nuevo_estado else "Artículo desactivado.",
    )
    return redirect("catalogo_listar")



# Presenta la ficha del insumo y habilita informacion adicional segun las facultades del usuario.
@facultad_requerida("ver_catalogo")
def articulo_detalle(request, pk):
    articulo = get_object_or_404(Articulo.objects.select_related("categoria"), pk=pk)
    contexto = contexto_catalogo(request.user, "Detalle del artículo")
    especificaciones, especificaciones_error = _leer_especificaciones(articulo)
    contexto["articulo"] = articulo
    contexto["especificaciones"] = especificaciones
    contexto["especificaciones_no_disponibles"] = especificaciones_error
    if contexto["perm"]["ver_costos"]:
        contexto["precios"] = ultimas_compras(articulo.pk).select_related("factura__proveedor")
    return render(request, "catalogo/articulo_detalle.html", contexto)
