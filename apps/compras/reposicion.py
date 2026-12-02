import logging

from django import forms
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import DatabaseError, transaction
from django.db.models import F, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods

from apps.bodega.models import Articulo, BitacoraAuditoria
from apps.empleados.contexto import contexto_operativo
from apps.empleados.decorators import facultad_requerida
from apps.empleados.roles import puede
from .models import SolicitudReposicion


logger = logging.getLogger(__name__)


# Define los campos y validaciones que se aceptan en ReposicionForm.
class ReposicionForm(forms.Form):
    articulo = forms.ModelChoiceField(
        label="Artículo", queryset=Articulo.objects.filter(activo=True).filter(
            Q(stock_fisico__lte=F("stock_minimo")) | Q(stock_fisico__lte=F("stock_critico")),
        ).order_by("sku"),
    )
    cantidad = forms.IntegerField(label="Cantidad solicitada", min_value=1, max_value=2**31 - 1)
    motivo = forms.CharField(label="Observación", required=False, max_length=2000, widget=forms.Textarea(attrs={"rows": 3}))


# Define los campos y validaciones que se aceptan en DecisionReposicionForm.
class DecisionReposicionForm(forms.Form):
    estado = forms.ChoiceField(label="Decisión", choices=[
        (SolicitudReposicion.Estado.APROBADA, "Aprobar"),
        (SolicitudReposicion.Estado.RECHAZADA, "Rechazar"),
    ])
    motivo = forms.CharField(label="Motivo de la decisión", max_length=2000, widget=forms.Textarea(attrs={"rows": 3}))


# Verifica el rol y el stock bajo bloqueo antes de crear una reposicion pendiente sin duplicarla.
@transaction.atomic
def crear_solicitud(usuario, datos):
    if not puede(usuario, "solicitar_reposicion"):
        raise PermissionDenied("Solo el administrador de bodega puede solicitar reposición.")
    articulo = Articulo.objects.select_for_update().get(pk=datos["articulo"].pk)
    if not articulo.activo or articulo.stock_fisico > max(articulo.stock_minimo, articulo.stock_critico):
        raise ValidationError("El artículo ya no está en stock mínimo o crítico.")
    if SolicitudReposicion.objects.filter(articulo=articulo, estado="PENDIENTE").exists():
        raise ValidationError("Este artículo ya tiene una solicitud pendiente. Revísala en el listado.")
    solicitud = SolicitudReposicion.objects.create(
        articulo=articulo, cantidad=datos["cantidad"], motivo=datos["motivo"], solicitante=usuario,
    )
    BitacoraAuditoria.objects.create(
        usuario=usuario, accion="CREAR", entidad="SolicitudReposicion", id_registro=solicitud.pk,
        valor_nuevo={"articulo_id": articulo.pk, "cantidad": solicitud.cantidad, "estado": solicitud.estado},
        detalle=solicitud.motivo,
    )
    return solicitud


# Bloquea la solicitud para registrar una unica decision junto con responsable y motivo.
@transaction.atomic
def decidir_solicitud(usuario, pk, datos):
    solicitud = get_object_or_404(SolicitudReposicion.objects.select_for_update(), pk=pk)
    if solicitud.estado != SolicitudReposicion.Estado.PENDIENTE:
        raise ValidationError("La solicitud ya fue resuelta. La decisión registrada se conserva.")
    solicitud.estado = datos["estado"]
    solicitud.responsable_decision = usuario
    solicitud.fecha_decision = timezone.now()
    solicitud.motivo_decision = datos["motivo"]
    solicitud.save(update_fields=["estado", "responsable_decision", "fecha_decision", "motivo_decision"])
    BitacoraAuditoria.objects.create(
        usuario=usuario, accion="DECIDIR", entidad="SolicitudReposicion", id_registro=solicitud.pk,
        valor_anterior={"estado": "PENDIENTE"}, valor_nuevo={"estado": solicitud.estado}, detalle=solicitud.motivo_decision,
    )
    return solicitud


# Asocia el listado y formularios de reposicion con la navegacion disponible para el usuario.
def contexto_reposicion(usuario, titulo, **datos):
    contexto = contexto_operativo(usuario)
    contexto.update(
        modulo_actual=contexto["modulos_operativos"].get("finanzas") or contexto["modulos_operativos"]["compras"],
        titulo_panel=titulo, **datos,
    )
    return contexto


# Lista solicitudes paginadas y permite limitar la consulta por estado.
@facultad_requerida("solicitar_reposicion", "resolver_reposicion")
@require_GET
def solicitudes_reposicion(request):
    solicitudes = SolicitudReposicion.objects.select_related("articulo", "solicitante", "responsable_decision")
    estado = request.GET.get("estado", "")
    if estado in SolicitudReposicion.Estado.values:
        solicitudes = solicitudes.filter(estado=estado)
    return render(request, "compras/reposicion.html", contexto_reposicion(
        request.user, "Solicitudes de reposición", pagina=Paginator(solicitudes, 20).get_page(request.GET.get("pagina")),
        estados=SolicitudReposicion.Estado.choices, estado=estado,
    ))


# Valida el pedido y presenta errores recuperables sin crear solicitudes incompletas.
@facultad_requerida("solicitar_reposicion")
@require_http_methods(["GET", "POST"])
def nueva_reposicion(request):
    form = ReposicionForm(request.POST if request.method == "POST" else None, initial={"articulo": request.GET.get("articulo")})
    if form.is_valid():
        try:
            crear_solicitud(request.user, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        except (DatabaseError, Articulo.DoesNotExist):
            logger.exception("No se pudo registrar la solicitud de reposición.")
            form.add_error(None, "No se pudo guardar la solicitud. Revisa el listado antes de reintentar.")
        else:
            messages.success(request, "Solicitud enviada a Finanzas, pendiente de aprobación.")
            return redirect("reposiciones")
    return render(request, "compras/reposicion.html", contexto_reposicion(request.user, "Solicitar reposición", form=form))


# Procesa la aprobacion o rechazo conservando la decision ya registrada ante reenvios.
@facultad_requerida("resolver_reposicion")
@require_http_methods(["GET", "POST"])
def resolver_reposicion(request, pk):
    solicitud = get_object_or_404(SolicitudReposicion.objects.select_related("articulo", "solicitante"), pk=pk)
    form = DecisionReposicionForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        try:
            decidir_solicitud(request.user, pk, form.cleaned_data)
        except ValidationError as error:
            form.add_error(None, error)
        except DatabaseError:
            logger.exception("No se pudo resolver la solicitud de reposición.")
            form.add_error(None, "No se pudo guardar la decisión. Revisa el listado antes de reintentar.")
        else:
            messages.success(request, "Decisión registrada.")
            return redirect("reposiciones")
    return render(request, "compras/reposicion.html", contexto_reposicion(
        request.user, f"Resolver solicitud #{solicitud.pk}", form=form, solicitud=solicitud,
    ))
