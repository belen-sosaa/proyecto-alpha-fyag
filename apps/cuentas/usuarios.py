from django.contrib import messages
from django.contrib.auth import SESSION_KEY, get_user_model
from django.contrib.auth.models import Group
from django.contrib.sessions.models import Session
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods, require_POST, require_safe

from apps.bodega.models import BitacoraAuditoria, PerfilUsuario
from apps.bodega.views import contexto_operativo
from .decorators import facultad_requerida
from .forms import AltaUsuarioForm
from .roles import rol_principal


Usuario = get_user_model()
ENTIDAD_AUDITORIA = "Usuario"


def _contexto(request, titulo):
    # Prepara el panel y deja Usuarios como la opción activa del menú.
    contexto = contexto_operativo(request.user)
    contexto.update(modulo_actual=contexto["modulos_operativos"]["usuarios"], titulo_panel=titulo)
    return contexto


@never_cache
@facultad_requerida("gestionar_usuarios")
@require_safe
def usuarios(request):
    # Lista las cuentas con su estado de acceso. La búsqueda acepta fragmentos de nombre, usuario o
    # RUT.
    consulta = request.GET.get("q", "").strip()[:120]
    cuentas = Usuario.objects.select_related("perfilusuario").order_by("last_name", "first_name", "pk")
    for termino in consulta.split():
        cuentas = cuentas.filter(
            Q(first_name__icontains=termino) | Q(last_name__icontains=termino) | Q(username__icontains=termino)
            | Q(perfilusuario__rut__icontains=termino.replace(".", "")),
        )
    contexto = _contexto(request, "Usuarios")
    contexto.update(consulta=consulta, ahora=timezone.now(), pagina=Paginator(cuentas, 20).get_page(request.GET.get("pagina")))
    return render(request, "cuentas/usuarios.html", contexto)


@never_cache
@facultad_requerida("gestionar_usuarios")
@require_http_methods(["GET", "POST"])
def alta_usuario(request):
    # Crea la cuenta, el perfil con RUT, el rol y la entrada de bitácora en una sola transacción.
    form = AltaUsuarioForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        rut, rol = form.cleaned_data["rut"], form.cleaned_data["rol"]
        try:
            with transaction.atomic():
                cuenta = form.save()
                PerfilUsuario.objects.create(usuario=cuenta, rut=rut)
                grupo, _ = Group.objects.get_or_create(name=rol)
                cuenta.groups.add(grupo)
                BitacoraAuditoria.objects.create(
                    usuario=request.user, accion="CREAR", entidad=ENTIDAD_AUDITORIA, id_registro=cuenta.pk,
                    valor_nuevo={"activo": cuenta.is_active, "rol": rol}, detalle="Cuenta de acceso creada.",
                )
        except IntegrityError:
            if not form.rut_en_uso(rut):
                raise
            form.add_error("rut", "Ya existe una cuenta con ese RUT.")
        else:
            messages.success(request, "Usuario creado correctamente.")
            return redirect("usuario_detalle", pk=cuenta.pk)
    return render(request, "cuentas/usuarios.html", {**_contexto(request, "Nuevo usuario"), "form": form})


@never_cache
@facultad_requerida("gestionar_usuarios")
@require_safe
def detalle_usuario(request, pk):
    # Reúne las acciones de la persona y los cambios que Gerencia hizo sobre su cuenta, ordenados
    # desde el más reciente.
    cuenta = get_object_or_404(Usuario.objects.select_related("perfilusuario"), pk=pk)
    perfil = getattr(cuenta, "perfilusuario", None)
    bloqueo_temporal = perfil and perfil.bloqueado_hasta and perfil.bloqueado_hasta > timezone.now()
    actividad = BitacoraAuditoria.objects.filter(
        Q(usuario=cuenta) | Q(entidad=ENTIDAD_AUDITORIA, id_registro=cuenta.pk),
    ).select_related("usuario").order_by("-fecha_hora", "-pk")
    contexto = _contexto(request, "Ficha de usuario")
    contexto.update(
        cuenta=cuenta, rol_cuenta=rol_principal(cuenta), bloqueo_temporal=bloqueo_temporal,
        puede_cambiar_acceso=cuenta.pk != request.user.pk and not cuenta.is_superuser,
        pagina=Paginator(actividad, 20).get_page(request.GET.get("pagina")),
    )
    return render(request, "cuentas/usuarios.html", contexto)


def _cerrar_sesiones(cuenta):
    # Las sesiones de este proyecto se guardan en la base de datos de Django.
    # Elimina solo las sesiones vigentes que pertenecen a esta cuenta para que su acceso anterior
    # deje de funcionar.
    claves = [
        sesion.pk for sesion in Session.objects.filter(expire_date__gt=timezone.now()).iterator()
        if sesion.get_decoded().get(SESSION_KEY) == str(cuenta.pk)
    ]
    if claves:
        Session.objects.filter(pk__in=claves).delete()


@never_cache
@facultad_requerida("gestionar_usuarios")
@require_POST
@transaction.atomic
def cambiar_acceso_usuario(request, pk, *, bloquear):
    # El login por RUT también toma el bloqueo del perfil antes de autenticar.
    # Aplica el estado solicitado y lo registra en la bitácora. Al desbloquear también limpia los
    # intentos fallidos.
    perfil = PerfilUsuario.objects.select_for_update().filter(usuario_id=pk).first()
    cuenta = get_object_or_404(Usuario.objects.select_for_update(), pk=pk)
    # Evita que el gerente cierre su propio acceso y deja la administración técnica al sistema.
    if cuenta.pk == request.user.pk or cuenta.is_superuser:
        raise PermissionDenied("La cuenta seleccionada está protegida en este panel.")

    bloqueo_previo = perfil.bloqueado_hasta if perfil else None
    limpiar_intentos = not bloquear and perfil and (perfil.intentos_fallidos or bloqueo_previo)
    activo = not bloquear
    if cuenta.is_active == activo and not limpiar_intentos:
        messages.info(request, "La cuenta ya tiene el estado solicitado.")
        return redirect("usuario_detalle", pk=pk)

    estado_anterior = {"activo": cuenta.is_active, "bloqueado_hasta": bloqueo_previo.isoformat() if bloqueo_previo else None}
    if cuenta.is_active != activo:
        cuenta.is_active = activo
        cuenta.save(update_fields=["is_active"])
        # Elimina las sesiones guardadas para que el desbloqueo exija iniciar sesión de nuevo.
        _cerrar_sesiones(cuenta)
    if limpiar_intentos:
        perfil.intentos_fallidos = 0
        perfil.bloqueado_hasta = None
        perfil.save(update_fields=["intentos_fallidos", "bloqueado_hasta"])
    detalle = "Cuenta bloqueada por Gerencia." if bloquear else "Cuenta desbloqueada por Gerencia."
    BitacoraAuditoria.objects.create(
        usuario=request.user, accion="BLOQUEAR" if bloquear else "DESBLOQUEAR",
        entidad=ENTIDAD_AUDITORIA, id_registro=pk, valor_anterior=estado_anterior,
        valor_nuevo={"activo": cuenta.is_active, "bloqueado_hasta": perfil.bloqueado_hasta.isoformat() if perfil and perfil.bloqueado_hasta else None},
        detalle=detalle,
    )
    messages.success(request, detalle)
    return redirect("usuario_detalle", pk=pk)
