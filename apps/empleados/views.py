import ipaddress
import logging
import re

from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView, LogoutView
from django.contrib import messages
from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import DatabaseError
from django.db import models
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import salted_hmac
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.csrf import csrf_failure
from django.views.decorators.http import require_POST, require_safe, require_http_methods

from apps.bodega.models import (
    Articulo,
    BitacoraAuditoria,
    ConteoInventario,
    MovimientoCardex,
    Obra,
)
from apps.compras.models import FacturaCompra
from apps.despachos.models import Despacho
from apps.empleados.contexto import MODULOS_DEL_PANEL, contexto_operativo
from apps.empleados.decorators import facultad_requerida
from apps.empleados.forms import AccesoRUTForm, EmpleadoForm, FotoPerfilForm, VacacionForm
from apps.empleados.models import Empleado, PerfilUsuario, Vacacion, normalizar_rut
from apps.empleados.roles import ADMIN_BODEGA


logger = logging.getLogger(__name__)


class AccesoView(LoginView):
    template_name = "empleados/login.html"
    authentication_form = AccesoRUTForm

    def form_invalid(self, form):
        identificador = (self.request.POST.get("rut") or "").strip().upper()
        try:
            rut = normalizar_rut(identificador)
        except ValidationError:
            rut = ""
        perfil = (
            PerfilUsuario.objects.select_related("usuario").filter(rut=rut).first()
            if rut else None
        )

        contexto = {}
        ip_remota = self.request.META.get("REMOTE_ADDR", "")
        try:
            contexto["ip"] = ipaddress.ip_address(ip_remota).compressed
        except ValueError:
            pass

        if identificador:
            contexto["identificador_fingerprint"] = salted_hmac(
                "apps.empleados.login_identifier",
                rut or identificador,
                secret=settings.SECRET_KEY,
                algorithm="sha256",
            ).hexdigest()
        if self.request.session.session_key:
            contexto["sesion_fingerprint"] = salted_hmac(
                "apps.empleados.login_session",
                self.request.session.session_key,
                secret=settings.SECRET_KEY,
                algorithm="sha256",
            ).hexdigest()

        try:
            BitacoraAuditoria.objects.create(
                usuario=perfil.usuario if perfil else None,
                accion="LOGIN_FALLIDO",
                entidad="InicioSesion",
                id_registro=perfil.usuario_id if perfil else 0,
                valor_nuevo={"resultado": "rechazado", "contexto": contexto},
                detalle="Intento de inicio de sesión rechazado.",
            )
        except DatabaseError:
            logger.exception("No se pudo registrar el intento fallido de inicio de sesión.")

        return super().form_invalid(form)


class CerrarSesionView(LogoutView):
    http_method_names = ["post", "options"]


@never_cache
def fallo_csrf(request, reason=""):
    if request.method != "POST" or not request.resolver_match or request.resolver_match.url_name != "login":
        return csrf_failure(request, reason=reason)

    destino = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(
        destino, {request.get_host()}, require_https=request.is_secure(),
    ):
        destino = ""
    return render(request, AccesoView.template_name, {
        "error_csrf": True,
        "next": destino,
    }, status=403)


@login_required
@require_POST
def actualizar_perfil(request):
    destino = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(
        destino, {request.get_host()}, require_https=request.is_secure(),
    ):
        destino = reverse("inicio")

    perfil = get_object_or_404(PerfilUsuario, usuario=request.user)
    if "eliminar_foto" in request.POST:
        if perfil.foto_perfil:
            perfil.foto_perfil.delete(save=False)
            perfil.foto_perfil = None
            perfil.save(update_fields=["foto_perfil"])
            messages.success(request, "Foto de perfil eliminada.")
        else:
            messages.info(request, "No hay una foto de perfil para eliminar.")
        return redirect(destino)

    formulario = FotoPerfilForm(request.POST, request.FILES, instance=perfil)
    if formulario.is_valid():
        if formulario.has_changed():
            foto_anterior = perfil.foto_perfil.name if perfil.foto_perfil else ""
            perfil = formulario.save()
            foto_nueva = perfil.foto_perfil.name if perfil.foto_perfil else ""
            if foto_anterior and foto_anterior != foto_nueva:
                try:
                    perfil.foto_perfil.storage.delete(foto_anterior)
                except OSError:
                    messages.warning(
                        request,
                        "La foto se actualizó, pero no se pudo retirar el archivo anterior.",
                    )
            messages.success(request, "Foto de perfil actualizada.")
        else:
            messages.info(request, "Selecciona una foto antes de guardar.")
    else:
        errores = " ".join(
            mensaje for mensajes in formulario.errors.values() for mensaje in mensajes
        )
        messages.error(request, errores or "No se pudo actualizar la foto de perfil.")
    return redirect(destino)


def indicadores_inicio(contexto):
    permisos = contexto["perm"]
    with timezone.override("America/Santiago"):
        hoy = timezone.localdate()
        inicio_mes = hoy.replace(day=1)
        if permisos["ver_catalogo"]:
            critico = Q(stock_fisico__lte=models.F("stock_critico"))
            bajo = Q(
                stock_fisico__gt=models.F("stock_critico"),
                stock_fisico__lte=models.F("stock_minimo"),
            )
            stock = Articulo.objects.aggregate(
                total=Count("pk"), criticos=Count("pk", filter=critico),
                bajos=Count("pk", filter=bajo),
            )
            stock["normales"] = stock["total"] - stock["criticos"] - stock["bajos"]
            contexto["resumen_stock"] = stock
            contexto["distribucion_stock"] = (
                ("Crítico", stock["criticos"], "critico"),
                ("Bajo", stock["bajos"], "bajo"),
                ("Normal", stock["normales"], "normal"),
            )
            contexto["alertas_stock"] = list(
                Articulo.objects.filter(critico | bajo).order_by("stock_fisico", "sku").only(
                    "sku", "descripcion", "stock_fisico", "stock_critico", "stock_minimo", "unidad_medida",
                )[:5],
            )
        if permisos["gestionar_obras"] or permisos["consultar_despachos"]:
            contexto["obras_activas"] = Obra.objects.filter(
                Q(estado__iexact="ACTIVA")
                | Q(estado__iexact="EN_PROCESO")
                | Q(estado__iexact="En proceso")
            ).count()
        if permisos["reporte_ingresos"]:
            facturas = FacturaCompra.objects.filter(
                fecha_emision__range=(inicio_mes, hoy),
                tipo_documento__in=(
                    FacturaCompra.TipoDocumento.FACTURA,
                    FacturaCompra.TipoDocumento.BOLETA,
                ),
            )
            calculos = {"cantidad": Count("pk")}
            if permisos["ver_costos"]:
                calculos["total"] = Sum("total", default=0)
            contexto["compras_mes"] = facturas.aggregate(**calculos)
        if permisos["reporte_cardex"]:
            movimientos = MovimientoCardex.objects.all()
            contexto["actividad_cardex"] = list(
                movimientos.select_related("articulo", "obra").order_by("-fecha_hora", "-pk")[:6],
            )
            contexto["uso_materiales"] = list(
                movimientos.filter(
                    tipo__in=(MovimientoCardex.Tipo.DESPACHO, MovimientoCardex.Tipo.USO_INTERNO),
                    fecha_hora__date__range=(inicio_mes, hoy),
                ).values(unidad=models.F("articulo__unidad_medida"))
                .annotate(cantidad=Sum("cantidad")).order_by("unidad"),
            )
            contexto["max_uso_materiales"] = max(
                (fila["cantidad"] for fila in contexto["uso_materiales"]), default=1,
            )


@login_required
def vista_inicio(request):
    contexto = contexto_operativo(request.user)
    modulo_actual = contexto["modulos_operativos"]["inicio"]
    contexto.update(modulo_actual=modulo_actual, titulo_panel=modulo_actual["nombre"])
    indicadores_inicio(contexto)
    if contexto["perm"]["despachar"]:
        ultimos = Despacho.objects.filter(tipo_movimiento__iexact="DESPACHO")
        if contexto["rol_actual"] != ADMIN_BODEGA and not contexto["perm"]["consultar_despachos"]:
            ultimos = ultimos.filter(usuario=request.user)
        contexto["ultimos_despachos"] = (
            ultimos.select_related("articulo", "obra")
            .order_by("-fecha_despacho", "-pk")[:5]
        )
    return render(request, "bodega/bodega.html", contexto)


@login_required
def vista_panel_operativo(request):
    contexto = contexto_operativo(request.user)
    modulo = next(
        (clave for clave in contexto["modulos_operativos"] if clave in MODULOS_DEL_PANEL),
        None,
    )
    if modulo == "bodega":
        from apps.bodega.views import vista_bodega

        return vista_bodega(request)
    if modulo == "auditoria":
        from apps.bodega.views import vista_auditoria

        return vista_auditoria(request)
    if modulo == "compras":
        from apps.compras.views import vista_panel_compras

        return vista_panel_compras(request)
    if modulo == "finanzas":
        from apps.compras.views import vista_panel_finanzas

        return vista_panel_finanzas(request)

    contexto.update(modulo_actual={}, titulo_panel="Panel operativo")
    return render(request, "bodega/bodega.html", contexto)


def contexto_empleados(usuario, titulo):
    contexto = contexto_operativo(usuario)
    contexto.update(titulo_panel=titulo, modulo_actual=contexto["modulos_operativos"]["administracion"])
    return contexto


@never_cache
@facultad_requerida("ver_empleados")
@require_safe
def empleados(request):
    consulta = request.GET.get("q", "").strip()[:120]
    fichas = Empleado.objects.all()
    for termino in consulta.split():
        filtro = Q(nombres__icontains=termino) | Q(apellidos__icontains=termino) | Q(cargo__icontains=termino)
        posible_rut = termino.replace(".", "")
        if re.fullmatch(r"[0-9][0-9kK-]*", posible_rut):
            filtro |= Q(rut__icontains=posible_rut)
        fichas = fichas.filter(filtro)
    contexto = contexto_empleados(request.user, "Empleados")
    contexto.update(consulta=consulta, pagina=Paginator(fichas, 20).get_page(request.GET.get("pagina")))
    return render(request, "empleados/empleados.html", contexto)


@never_cache
@facultad_requerida("ver_empleados")
@require_safe
def detalle_empleado(request, pk):
    contexto = contexto_empleados(request.user, "Ficha de empleado")
    contexto["empleado"] = get_object_or_404(Empleado, pk=pk)
    return render(request, "empleados/empleados.html", contexto)


@never_cache
@facultad_requerida("gestionar_empleados")
@require_http_methods(["GET", "POST"])
def editar_empleado(request, pk=None):
    empleado = get_object_or_404(Empleado, pk=pk) if pk is not None else None
    form = EmpleadoForm(request.POST if request.method == "POST" else None, instance=empleado)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                empleado = form.save()
        except IntegrityError:
            if not Empleado.objects.exclude(pk=pk).filter(rut=form.instance.rut).exists():
                raise
            form.add_error("rut", "Ya existe una ficha con ese RUT.")
        else:
            messages.success(request, "Ficha de empleado guardada.")
            return redirect("empleados:detalle", pk=empleado.pk)
    contexto = contexto_empleados(request.user, "Nuevo empleado" if pk is None else "Editar empleado")
    contexto.update(form=form, volver=empleado)
    return render(request, "empleados/empleados.html", contexto)


@never_cache
@facultad_requerida("gestionar_empleados")
@require_http_methods(["GET", "POST"])
def editar_vacacion(request, pk, vacacion_id=None):
    empleado = get_object_or_404(Empleado, pk=pk)
    vacacion = (
        get_object_or_404(empleado.vacaciones, pk=vacacion_id)
        if vacacion_id is not None else Vacacion(empleado=empleado)
    )
    form = VacacionForm(request.POST if request.method == "POST" else None, instance=vacacion)
    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, "Período de vacaciones guardado.")
        return redirect("empleados:detalle", pk=empleado.pk)
    contexto = contexto_empleados(request.user, "Registrar vacaciones" if vacacion_id is None else "Editar vacaciones")
    contexto.update(form=form, volver=empleado)
    return render(request, "empleados/empleados.html", contexto)
