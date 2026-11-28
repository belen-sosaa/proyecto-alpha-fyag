from django.contrib import messages
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.db.models.deletion import ProtectedError
from django.shortcuts import get_object_or_404, redirect, render
from pymongo.errors import PyMongoError

from apps.bodega.models import Articulo, BitacoraAuditoria, Categoria
from apps.bodega.views import contexto_operativo
from apps.catalogo.especificaciones import guardar_especificaciones
from apps.catalogo.forms import ArticuloCatalogoForm, ArticuloForm
from apps.compras.views import ultimas_compras
from apps.cuentas.decorators import facultad_requerida
from apps.despachos.models import Despacho


def contexto_catalogo(usuario, titulo="Catálogo de insumos"):
    # Marca el Catálogo como sección activa y prepara el título de la pantalla.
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
        "stock_fisico": articulo.stock_fisico,
        "stock_minimo": articulo.stock_minimo,
        "stock_critico": articulo.stock_critico,
    }


def _finalizar_guardado_catalogo(request, articulo, datos, mensaje):
    # Intenta guardar la ficha técnica después del alta o la edición. Si MongoDB falla, conserva el
    # artículo y avisa dónde reintentar.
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


@facultad_requerida("ver_catalogo")
def catalogo_listar(request):
    # Busca artículos por código, descripción o ubicación y permite acotar los resultados a una
    # categoría.
    busqueda = request.GET.get("q", "").strip()
    categoria_id = request.GET.get("categoria", "").strip()
    articulos = Articulo.objects.select_related("categoria").order_by("sku")
    if busqueda:
        articulos = articulos.filter(
            Q(sku__icontains=busqueda)
            | Q(descripcion__icontains=busqueda)
            | Q(codigo_barras__icontains=busqueda)
            | Q(ubicacion_fisica__icontains=busqueda)
        )
    if categoria_id:
        articulos = (
            articulos.filter(categoria_id=int(categoria_id))
            if categoria_id.isdecimal() else articulos.none()
        )
    contexto = contexto_catalogo(request.user)
    return render(request, "catalogo/catalogo.html", {
        **contexto,
        "articulos": articulos,
        "categorias": Categoria.objects.order_by("nombre"),
        "q": busqueda,
        "categoria_seleccionada": categoria_id,
        "mostrar_cardex": "auditoria" in contexto["modulos_operativos"],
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
            messages.success(request, "Artículo creado correctamente.")
            return redirect("bodega_web")
    return render(request, "catalogo/articulo_form.html", {
        **contexto_catalogo(request.user, "Nuevo artículo"), "form": form,
    })


@facultad_requerida("ingresar_articulo")
def catalogo_crear(request):
    # Crea el insumo y guarda su auditoría antes de intentar registrar las especificaciones
    # técnicas.
    contexto = contexto_catalogo(request.user, "Crear insumo")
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


@facultad_requerida("editar_articulo")
def catalogo_editar(request, pk):
    # Guarda los cambios de la ficha y deja en la bitácora los datos anteriores y los nuevos.
    contexto = contexto_catalogo(request.user, "Editar insumo")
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
        form = ArticuloCatalogoForm(instance=articulo)
    return render(request, "catalogo/catalogo.html", {
        **contexto, "form": form,
    })


@facultad_requerida("eliminar_articulo")
def catalogo_eliminar(request, pk):
    # Comprueba que el insumo esté sin stock y sin registros asociados antes de eliminarlo.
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



@facultad_requerida("ver_catalogo")
def articulo_detalle(request, pk):
    # Muestra la ficha del insumo y añade el historial de compras cuando el rol puede consultar
    # costos.
    articulo = get_object_or_404(Articulo.objects.select_related("categoria"), pk=pk)
    contexto = contexto_catalogo(request.user, "Detalle del artículo")
    contexto["articulo"] = articulo
    if contexto["perm"]["ver_costos"]:
        contexto["precios"] = ultimas_compras(articulo.pk).select_related("factura__proveedor")
    return render(request, "catalogo/articulo_detalle.html", contexto)
