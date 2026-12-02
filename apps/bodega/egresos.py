import json
import logging

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import DatabaseError
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from apps.empleados.contexto import contexto_operativo
from apps.compras.models import EntidadComercial
from apps.empleados.roles import ADMIN_BODEGA, GERENTE, puede, rol_principal
from .models import Articulo, BitacoraAuditoria, MovimientoCardex
from .views import (
    MAX_STOCK,
    StockInsuficiente,
    _guardar_ajuste,
    _guardar_egreso,
    _guardar_uso_interno,
)


logger = logging.getLogger(__name__)
ERROR_GUARDADO = "No se pudo registrar el egreso. Vuelve a intentarlo."


# Define los campos y validaciones que se aceptan en MermaForm.
class MermaForm(forms.Form):
    articulo_id = forms.ModelChoiceField(
        queryset=Articulo.objects.order_by("sku"), label="Artículo",
        empty_label="Selecciona un artículo",
    )
    cantidad = forms.IntegerField(min_value=1, max_value=2**31 - 1, label="Cantidad")
    justificacion = forms.CharField(
        label="Motivo", max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3}),
        error_messages={"required": "La justificación es obligatoria."},
    )


# Define los campos y validaciones que se aceptan en DevolucionForm.
class DevolucionForm(MermaForm):
    proveedor_id = forms.ModelChoiceField(
        queryset=EntidadComercial.proveedores().order_by("razon_social", "pk"),
        label="Proveedor", empty_label="Selecciona un proveedor",
    )
    documento_referencia = forms.CharField(
        label="Documento asociado (opcional)", max_length=100, required=False,
    )


EGRESOS = {
    MovimientoCardex.Tipo.MERMA: ("registrar_merma", MermaForm, "Registrar merma"),
    MovimientoCardex.Tipo.DEVOLUCION: ("registrar_devolucion", DevolucionForm, "Registrar devolución"),
}


# Selecciona el formulario de merma o devolucion y aplica los permisos de esa operacion.
@login_required
@require_http_methods(["GET", "POST"])
def vista_egreso(request, tipo):
    facultad, formulario, titulo = EGRESOS[tipo]
    if not puede(request.user, facultad):
        raise PermissionDenied
    form = formulario(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            movimiento = _guardar_egreso(request.user, tipo, form.cleaned_data)
        except StockInsuficiente as error:
            form.add_error("cantidad", str(error))
        except Articulo.DoesNotExist:
            form.add_error("articulo_id", "El artículo ya no está disponible.")
        except EntidadComercial.DoesNotExist:
            form.add_error("proveedor_id", "El proveedor ya no está disponible.")
        except DatabaseError:
            logger.exception("Falló la transacción de %s.", tipo)
            messages.error(request, ERROR_GUARDADO)
        else:
            messages.success(request, f"{movimiento.get_tipo_display()} registrada. Stock disponible: {movimiento.stock_resultante}.")
            return redirect("bodega_web")
    contexto = contexto_operativo(request.user)
    contexto.update(
        modulo_actual=contexto["modulos_operativos"]["bodega"],
        titulo_panel=titulo,
        contenido_enmarcado=True,
        titulo=titulo,
        form=form,
    )
    if tipo == MovimientoCardex.Tipo.DEVOLUCION:
        devoluciones = MovimientoCardex.objects.filter(tipo=tipo).select_related(
            "articulo", "proveedor",
        ).order_by("-fecha_hora", "-pk")
        contexto["devoluciones"] = Paginator(devoluciones, 20).get_page(request.GET.get("pagina"))
    return render(request, "bodega/egreso.html", contexto)


# Unifica el formato de error para que el cliente identifique campos y causa del rechazo.
def _error_json(codigo, mensaje, estado, campos=None):
    return JsonResponse({"codigo": codigo, "mensaje": mensaje, "campos": campos or {}}, status=estado)


# Transforma el cuerpo JSON en datos del formulario de egreso correspondiente.
def _datos_json(request, tipo):
    try:
        datos = json.loads(request.body)
    except (ValueError, RecursionError) as error:
        raise ValidationError("Envía un objeto JSON válido.") from error
    if not isinstance(datos, dict):
        raise ValidationError("Envía un objeto JSON válido.")
    enteros = {"articulo_id", "cantidad"}
    if tipo == MovimientoCardex.Tipo.DEVOLUCION:
        enteros.add("proveedor_id")
    for campo in enteros & datos.keys():
        if type(datos[campo]) is not int or not 1 <= datos[campo] <= 2**63 - 1:
            raise ValidationError(f"{campo} debe ser un entero positivo.")
    for campo in {"justificacion", "documento_referencia"} & datos.keys():
        if not isinstance(datos[campo], str):
            raise ValidationError(f"{campo} debe ser texto.")
    return datos


# Valida permiso y datos de la API antes de descontar existencias mediante el servicio comun.
@require_POST
def registrar_egreso(request, tipo):
    facultad, formulario, _ = EGRESOS[tipo]
    if not request.user.is_authenticated:
        return _error_json("SESION_REQUERIDA", "Inicia sesión para continuar.", 401)
    if not puede(request.user, facultad):
        return _error_json("SIN_PERMISO", "Tu rol no permite esta operación.", 403)
    try:
        form = formulario(_datos_json(request, tipo))
    except ValidationError as error:
        return _error_json("DATOS_INVALIDOS", error.message, 400)
    if not form.is_valid():
        return _error_json("DATOS_INVALIDOS", "Revisa los campos indicados.", 400, dict(form.errors))
    try:
        movimiento = _guardar_egreso(request.user, tipo, form.cleaned_data)
    except StockInsuficiente as error:
        return _error_json("STOCK_INSUFICIENTE", str(error), 409)
    except (Articulo.DoesNotExist, EntidadComercial.DoesNotExist):
        return _error_json("REFERENCIA_NO_DISPONIBLE", "El artículo o proveedor ya no está disponible.", 409)
    except DatabaseError:
        logger.exception("Falló la transacción de %s.", tipo)
        return _error_json("ERROR_EGRESO", ERROR_GUARDADO, 500)
    return JsonResponse({
        "id": movimiento.pk, "tipo": movimiento.tipo, "articulo_id": movimiento.articulo_id,
        "usuario_id": movimiento.usuario_id, "proveedor_id": movimiento.proveedor_id,
        "obra_id": movimiento.obra_id, "fecha_hora": movimiento.fecha_hora,
        "cantidad": movimiento.cantidad, "stock_resultante": movimiento.stock_resultante,
        "justificacion": movimiento.justificacion, "documento_referencia": movimiento.documento_referencia,
        "despacho_id": None, "detalle_factura_id": None, "movimiento_original_id": None,
    }, status=201)


ROLES_AJUSTE = (GERENTE, ADMIN_BODEGA)
SENTIDOS_AJUSTE = (
    ("INCREMENTO", "Incremento (+)"),
    ("DISMINUCION", "Disminución (-)"),
)


# Define los campos y validaciones que se aceptan en UsoInternoForm.
class UsoInternoForm(forms.Form):
    articulo_id = forms.ModelChoiceField(
        queryset=Articulo.objects.order_by("sku"),
        label="Artículo",
        empty_label="Selecciona un artículo",
    )
    cantidad = forms.IntegerField(min_value=1, max_value=MAX_STOCK, label="Cantidad")
    destino = forms.CharField(
        label="Destino / solicitante",
        max_length=200,
        error_messages={"required": "El destino o solicitante es obligatorio."},
    )
    justificacion = forms.CharField(
        label="Observaciones / justificación",
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3}),
        error_messages={"required": "La justificación es obligatoria."},
    )

    # Exige un destino identificable para poder rastrear donde se utilizaron los materiales.
    def clean_destino(self):
        valor = self.cleaned_data["destino"].strip()
        if not valor:
            raise forms.ValidationError("El destino o solicitante es obligatorio.")
        return valor

    # Rechaza motivos vacios o compuestos solo por espacios antes de registrar el movimiento.
    def clean_justificacion(self):
        valor = self.cleaned_data["justificacion"].strip()
        if not valor:
            raise forms.ValidationError("La justificación es obligatoria.")
        return valor


# Define los campos y validaciones que se aceptan en AjusteInventarioForm.
class AjusteInventarioForm(forms.Form):
    articulo_id = forms.ModelChoiceField(
        queryset=Articulo.objects.order_by("sku"),
        label="Artículo",
        empty_label="Selecciona un artículo",
    )
    sentido = forms.ChoiceField(
        choices=SENTIDOS_AJUSTE,
        label="Sentido del ajuste",
    )
    cantidad = forms.IntegerField(min_value=1, max_value=MAX_STOCK, label="Cantidad")
    justificacion = forms.CharField(
        label="Justificación / motivo de corrección",
        max_length=2000,
        widget=forms.Textarea(attrs={"rows": 3}),
        error_messages={"required": "La justificación es obligatoria."},
    )

    # Rechaza motivos vacios o compuestos solo por espacios antes de registrar el movimiento.
    def clean_justificacion(self):
        valor = self.cleaned_data["justificacion"].strip()
        if not valor:
            raise forms.ValidationError("La justificación es obligatoria.")
        return valor


# Restringe los ajustes de inventario a los roles que pueden autorizar cambios de saldo.
def _puede_ajustar(usuario):
    return rol_principal(usuario) in ROLES_AJUSTE


# Registra materiales destinados a uso interno con destino y motivo identificables.
@login_required
@require_http_methods(["GET", "POST"])
def vista_uso_interno(request):
    if not puede(request.user, "registrar_merma"):
        raise PermissionDenied
    form = UsoInternoForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            movimiento = _guardar_uso_interno(request.user, form.cleaned_data)
        except StockInsuficiente as error:
            form.add_error("cantidad", str(error))
        except Articulo.DoesNotExist:
            form.add_error("articulo_id", "El artículo ya no está disponible.")
        except DatabaseError:
            logger.exception("Falló la transacción de uso interno.")
            messages.error(request, ERROR_GUARDADO)
        else:
            messages.success(
                request,
                f"Uso interno registrado. Stock físico resultante: {movimiento.stock_resultante}.",
            )
            return redirect("bodega_web")
    movimientos = MovimientoCardex.objects.filter(
        tipo=MovimientoCardex.Tipo.USO_INTERNO,
    ).select_related("articulo", "usuario").order_by("-fecha_hora", "-pk")
    contexto = contexto_operativo(request.user)
    contexto.update(
        modulo_actual=contexto["modulos_operativos"].get("bodega", {}),
        submodulo_activo="uso_interno",
        titulo_panel="Uso interno",
        contenido_enmarcado=True,
        titulo="Registrar uso interno",
        subtitulo="Registra salidas de materiales para consumo o traslado interno en instalaciones de FYAG.",
        icono_titulo="fa-dolly",
        texto_boton="Confirmar uso interno",
        clase_boton="boton-advertencia",
        form=form,
        historial_titulo="Movimientos de uso interno registrados",
        historial=Paginator(movimientos, 20).get_page(request.GET.get("pagina")),
    )
    return render(request, "bodega/movimiento_bodega.html", contexto)


# Procesa aumentos o disminuciones justificados y muestra validaciones en el formulario.
@login_required
@require_http_methods(["GET", "POST"])
def vista_ajuste(request):
    if not _puede_ajustar(request.user):
        raise PermissionDenied
    form = AjusteInventarioForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            movimiento = _guardar_ajuste(request.user, form.cleaned_data)
        except StockInsuficiente as error:
            form.add_error("cantidad", str(error))
        except Articulo.DoesNotExist:
            form.add_error("articulo_id", "El artículo ya no está disponible.")
        except DatabaseError:
            logger.exception("Falló la transacción de ajuste de inventario.")
            messages.error(request, "No se pudo registrar el ajuste. Vuelve a intentarlo.")
        else:
            messages.success(
                request,
                f"Ajuste registrado en Cardex. Stock físico resultante: {movimiento.stock_resultante}.",
            )
            return redirect("bodega_web")
    movimientos = MovimientoCardex.objects.filter(
        tipo=MovimientoCardex.Tipo.AJUSTE,
    ).select_related("articulo", "usuario").order_by("-fecha_hora", "-pk")
    contexto = contexto_operativo(request.user)
    contexto.update(
        modulo_actual=contexto["modulos_operativos"].get("bodega", {}),
        submodulo_activo="ajuste",
        titulo_panel="Ajuste de stock",
        contenido_enmarcado=True,
        titulo="Registrar ajuste de inventario",
        subtitulo="Corrección auditable sin borrar registros previos del Cardex. Requiere justificación obligatoria.",
        icono_titulo="fa-sliders",
        texto_boton="Confirmar ajuste",
        clase_boton="boton-primario",
        form=form,
        historial_titulo="Ajustes registrados",
        historial=Paginator(movimientos, 20).get_page(request.GET.get("pagina")),
    )
    return render(request, "bodega/movimiento_bodega.html", contexto)


# Extrae campos del movimiento y rechaza JSON que no tenga la estructura esperada.
def _datos_json_movimiento(request, campos_texto):
    try:
        datos = json.loads(request.body)
    except (ValueError, RecursionError) as error:
        raise ValidationError("Envía un objeto JSON válido.") from error
    if not isinstance(datos, dict):
        raise ValidationError("Envía un objeto JSON válido.")
    for campo in {"articulo_id", "cantidad"} & datos.keys():
        if type(datos[campo]) is not int or not 1 <= datos[campo] <= 2**63 - 1:
            raise ValidationError(f"{campo} debe ser un entero positivo.")
    for campo in campos_texto & datos.keys():
        if not isinstance(datos[campo], str):
            raise ValidationError(f"{campo} debe ser texto.")
    return datos


# Aplica el flujo de consumo interno desde la API con las mismas reglas de la pantalla.
@require_POST
def registrar_uso_interno(request):
    if not request.user.is_authenticated:
        return _error_json("SESION_REQUERIDA", "Inicia sesión para continuar.", 401)
    if not puede(request.user, "registrar_merma"):
        return _error_json("SIN_PERMISO", "Tu rol no permite esta operación.", 403)
    try:
        form = UsoInternoForm(_datos_json_movimiento(request, {"destino", "justificacion"}))
    except ValidationError as error:
        return _error_json("DATOS_INVALIDOS", error.message, 400)
    if not form.is_valid():
        return _error_json("DATOS_INVALIDOS", "Revisa los campos indicados.", 400, dict(form.errors))
    try:
        movimiento = _guardar_uso_interno(request.user, form.cleaned_data)
    except StockInsuficiente as error:
        return _error_json("STOCK_INSUFICIENTE", str(error), 409)
    except Articulo.DoesNotExist:
        return _error_json("REFERENCIA_NO_DISPONIBLE", "El artículo ya no está disponible.", 409)
    except DatabaseError:
        logger.exception("Falló la transacción de uso interno.")
        return _error_json("ERROR_EGRESO", ERROR_GUARDADO, 500)
    return JsonResponse({
        "id": movimiento.pk,
        "tipo": movimiento.tipo,
        "articulo_id": movimiento.articulo_id,
        "usuario_id": movimiento.usuario_id,
        "fecha_hora": movimiento.fecha_hora,
        "cantidad": movimiento.cantidad,
        "stock_resultante": movimiento.stock_resultante,
        "destino": form.cleaned_data["destino"],
        "justificacion": movimiento.justificacion,
        "documento_referencia": movimiento.documento_referencia,
    }, status=201)


# Aplica ajustes desde la API sin permitir cantidades que invaliden el inventario.
@require_POST
def registrar_ajuste(request):
    if not request.user.is_authenticated:
        return _error_json("SESION_REQUERIDA", "Inicia sesión para continuar.", 401)
    if not _puede_ajustar(request.user):
        return _error_json("SIN_PERMISO", "Tu rol no permite esta operación.", 403)
    try:
        form = AjusteInventarioForm(_datos_json_movimiento(request, {"sentido", "justificacion"}))
    except ValidationError as error:
        return _error_json("DATOS_INVALIDOS", error.message, 400)
    if not form.is_valid():
        return _error_json("DATOS_INVALIDOS", "Revisa los campos indicados.", 400, dict(form.errors))
    try:
        movimiento = _guardar_ajuste(request.user, form.cleaned_data)
    except StockInsuficiente as error:
        return _error_json("STOCK_INSUFICIENTE", str(error), 409)
    except Articulo.DoesNotExist:
        return _error_json("REFERENCIA_NO_DISPONIBLE", "El artículo ya no está disponible.", 409)
    except DatabaseError:
        logger.exception("Falló la transacción de ajuste de inventario.")
        return _error_json("ERROR_AJUSTE", "No se pudo registrar el ajuste. Vuelve a intentarlo.", 500)
    return JsonResponse({
        "id": movimiento.pk,
        "tipo": movimiento.tipo,
        "sentido": form.cleaned_data["sentido"],
        "articulo_id": movimiento.articulo_id,
        "usuario_id": movimiento.usuario_id,
        "fecha_hora": movimiento.fecha_hora,
        "cantidad": movimiento.cantidad,
        "stock_resultante": movimiento.stock_resultante,
        "justificacion": movimiento.justificacion,
    }, status=201)
