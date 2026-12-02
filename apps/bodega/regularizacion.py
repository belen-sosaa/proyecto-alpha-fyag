import logging
from decimal import Decimal

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_http_methods

from apps.empleados.contexto import contexto_operativo
from apps.empleados.decorators import facultad_requerida
from apps.empleados.roles import puede
from .views import MAX_STOCK, StockInsuficiente, _guardar_ajuste
from .models import (
    Articulo, BitacoraAuditoria, ConteoInventario, CorreccionMovimiento,
    DetalleConteoInventario, MovimientoCardex, Obra, RegularizacionConteo,
)


logger = logging.getLogger(__name__)


# Define los campos y validaciones que se aceptan en MotivoForm.
class MotivoForm(forms.Form):
    motivo = forms.CharField(label="Motivo", max_length=2000, widget=forms.Textarea(attrs={"rows": 3}))


# Define los campos y validaciones que se aceptan en CorreccionForm.
class CorreccionForm(MotivoForm):
    cantidad_correcta = forms.IntegerField(
        label="Cantidad correcta del movimiento original", min_value=0, max_value=MAX_STOCK,
        help_text="Indica 0 para compensar toda la cantidad del movimiento.",
    )


# Bloquea el conteo y el articulo para aplicar su diferencia una sola vez y dejar auditoria.
@transaction.atomic
def regularizar_detalle(usuario, detalle_id, motivo):
    if not puede(usuario, "regularizar_conteo"):
        raise ValidationError("Tu rol no permite aprobar ajustes de conteo.")
    motivo = motivo.strip()
    if not motivo:
        raise ValidationError("Indica el motivo de la regularización.")
    detalle = get_object_or_404(DetalleConteoInventario.objects.select_for_update(), pk=detalle_id)
    articulo = Articulo.objects.select_for_update().get(pk=detalle.articulo_id)
    conteo = detalle.conteo
    if RegularizacionConteo.objects.filter(detalle=detalle).exists():
        raise ValidationError("Esta discrepancia ya está regularizada.")
    if conteo.estado != ConteoInventario.Estado.FINALIZADO or detalle.diferencia == 0:
        raise ValidationError("Solo se regularizan discrepancias de un conteo finalizado.")
    # Dos conteos tomados antes de un ajuste pueden representar la misma diferencia física.
    if RegularizacionConteo.objects.filter(
        detalle__articulo=articulo, movimiento__fecha_hora__gte=conteo.fecha_hora,
    ).exists():
        raise ValidationError("Otro conteo ya ajustó este artículo después de esta medición. Registra un nuevo conteo.")
    movimiento = _guardar_ajuste(usuario, {
        "articulo_id": articulo, "cantidad": abs(detalle.diferencia),
        "sentido": "INCREMENTO" if detalle.diferencia > 0 else "DISMINUCION",
        "justificacion": motivo, "conteo_origen": conteo,
        "documento_referencia": f"Conteo #{conteo.pk}, detalle #{detalle.pk}",
    })
    RegularizacionConteo.objects.create(detalle=detalle, movimiento=movimiento)
    BitacoraAuditoria.objects.create(
        usuario=usuario, accion="REGULARIZAR", entidad="DetalleConteoInventario", id_registro=detalle.pk,
        valor_nuevo={"movimiento_id": movimiento.pk, "diferencia": detalle.diferencia}, detalle=motivo,
    )
    return movimiento


def sentido_original(movimiento):
    # La bitácora también permite interpretar movimientos antiguos sin un campo de variación.
    evento = BitacoraAuditoria.objects.filter(
        entidad="MovimientoCardex", id_registro=movimiento.pk, accion="CREAR",
    ).first()
    if evento and isinstance(evento.valor_anterior, dict) and isinstance(evento.valor_nuevo, dict):
        anterior = evento.valor_anterior.get("stock_fisico")
        nuevo = evento.valor_nuevo.get("stock_fisico")
        if isinstance(anterior, int) and isinstance(nuevo, int) and abs(nuevo - anterior) == movimiento.cantidad:
            return 1 if nuevo > anterior else -1
    if movimiento.tipo == MovimientoCardex.Tipo.INGRESO:
        return 1
    if movimiento.tipo in {"DESPACHO", "MERMA", "DEVOLUCION", "REVERSA", "USO_INTERNO"}:
        return -1
    if (movimiento.justificacion or "").startswith("[INCREMENTO]"):
        return 1
    if (movimiento.justificacion or "").startswith("[DISMINUCION]"):
        return -1
    raise ValidationError("El historial de este movimiento no permite determinar su efecto sobre el stock.")


# Compensa el error con un nuevo movimiento y conserva intacto el registro original.
@transaction.atomic
def corregir_movimiento(usuario, movimiento_id, cantidad_correcta, motivo):
    if not puede(usuario, "corregir_movimiento"):
        raise ValidationError("Tu rol no permite corregir movimientos.")
    motivo = motivo.strip()
    if not motivo or type(cantidad_correcta) is not int or not 0 <= cantidad_correcta <= MAX_STOCK:
        raise ValidationError("Indica un motivo y una cantidad correcta dentro del rango de stock.")
    original = get_object_or_404(MovimientoCardex.objects.select_for_update(), pk=movimiento_id)
    if CorreccionMovimiento.objects.filter(original=original).exists():
        raise ValidationError("Este movimiento ya tiene una corrección registrada.")
    if cantidad_correcta == original.cantidad:
        raise ValidationError("La cantidad correcta debe ser distinta de la cantidad original.")
    # Mantiene el orden Obra -> Artículo que utiliza el registro de despachos.
    obra = Obra.objects.select_for_update().get(pk=original.obra_id) if original.obra_id else None
    articulo = Articulo.objects.select_for_update().get(pk=original.articulo_id)
    variacion = sentido_original(original) * (cantidad_correcta - original.cantidad)
    compensacion = _guardar_ajuste(usuario, {
        "articulo_id": articulo, "cantidad": abs(variacion),
        "sentido": "INCREMENTO" if variacion > 0 else "DISMINUCION",
        "justificacion": motivo, "obra": obra, "proveedor": original.proveedor,
        "costo_unitario": original.costo_unitario,
        "documento_referencia": f"Corrección de movimiento #{original.pk}",
        "movimiento_original_id": original.pk,
    })
    # Un ajuste con obra compensa costos con el mismo valor unitario histórico.
    if obra and original.costo_unitario is not None:
        costo_anterior = obra.costo_materiales
        obra.costo_materiales = Decimal(costo_anterior) - variacion * original.costo_unitario
        if not Decimal("0") <= obra.costo_materiales <= Decimal("999999999999.99"):
            raise ValidationError("La corrección dejaría el costo de materiales de la obra fuera del rango válido.")
        obra.save(update_fields=["costo_materiales"])
        BitacoraAuditoria.objects.create(
            usuario=usuario, accion="CORREGIR", entidad="Obra", id_registro=obra.pk,
            valor_anterior={"costo_materiales": str(costo_anterior)},
            valor_nuevo={"costo_materiales": str(obra.costo_materiales), "movimiento_id": compensacion.pk}, detalle=motivo,
        )
    CorreccionMovimiento.objects.create(original=original, compensacion=compensacion, cantidad_correcta=cantidad_correcta)
    return compensacion


# Solicita el motivo y aplica la regularizacion autorizada de una diferencia de inventario.
@facultad_requerida("regularizar_conteo")
@require_http_methods(["GET", "POST"])
def aprobar_discrepancia(request, detalle_id):
    detalle = get_object_or_404(DetalleConteoInventario.objects.select_related("articulo", "conteo"), pk=detalle_id)
    form = MotivoForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            regularizar_detalle(request.user, detalle.pk, form.cleaned_data["motivo"])
        except (ValidationError, StockInsuficiente) as error:
            form.add_error(None, error)
        except DatabaseError:
            logger.exception("No se pudo regularizar el conteo.")
            form.add_error(None, "No se pudo registrar el ajuste. Revisa el conteo antes de reintentar.")
        else:
            messages.success(request, "Discrepancia aprobada y ajuste registrado en Cardex.")
            return redirect("discrepancias_conteo", conteo_id=detalle.conteo_id)
    contexto = contexto_operativo(request.user)
    contexto.update(
        modulo_actual=contexto["modulos_operativos"]["bodega"], titulo_panel="Aprobar y regularizar discrepancia",
        detalle=detalle, form=form, volver_url=reverse("discrepancias_conteo", args=[detalle.conteo_id]), volver_nombre="conteo",
    )
    return render(request, "bodega/regularizacion.html", contexto)


# Muestra la trazabilidad del movimiento y ofrece correccion solo a quienes tienen permiso.
@facultad_requerida("reporte_cardex")
@require_http_methods(["GET", "POST"])
def detalle_movimiento(request, movimiento_id):
    original = get_object_or_404(MovimientoCardex.objects.select_related(
        "articulo", "obra", "usuario", "conteo_origen", "correccion__compensacion", "correccion_origen__original",
    ), pk=movimiento_id)
    form = None
    if puede(request.user, "corregir_movimiento"):
        form = CorreccionForm(request.POST if request.method == "POST" else None)
    elif request.method == "POST":
        raise PermissionDenied
    if form and form.is_valid():
        try:
            compensacion = corregir_movimiento(request.user, original.pk, form.cleaned_data["cantidad_correcta"], form.cleaned_data["motivo"])
        except (ValidationError, StockInsuficiente) as error:
            form.add_error(None, error)
        except DatabaseError:
            logger.exception("No se pudo corregir el movimiento.")
            form.add_error(None, "No se pudo registrar la corrección. Revisa el movimiento antes de reintentar.")
        else:
            messages.success(request, "Corrección registrada en Cardex.")
            return redirect("detalle_movimiento", movimiento_id=compensacion.pk)
    contexto = contexto_operativo(request.user)
    contexto.update(
        modulo_actual=contexto["modulos_operativos"]["reportes"], titulo_panel=f"Movimiento #{original.pk}",
        movimiento=original, form=form, volver_url=reverse("reportes:cardex"), volver_nombre="Cardex",
    )
    return render(request, "bodega/regularizacion.html", contexto)
