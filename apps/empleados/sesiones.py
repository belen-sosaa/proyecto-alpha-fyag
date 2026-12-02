"""Tiempo de inactividad validado en servidor, sin almacenar tokens de sesion."""
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import logout
from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.db import transaction
from django.dispatch import receiver
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.utils.crypto import salted_hmac
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from apps.bodega.models import BitacoraAuditoria
from .models import ActividadSesion


# Deriva un HMAC del identificador de sesion para rastrearlo sin guardar el token utilizable.
def huella(clave):
    return salted_hmac("fyag.idle-session", clave, algorithm="sha256").hexdigest()


# Obtiene el limite de inactividad desde la ultima actividad confirmada por el servidor.
def vencimiento(registro):
    return registro.ultima_actividad + timedelta(seconds=settings.SESSION_IDLE_TIMEOUT)


# Abre el seguimiento de actividad al autenticar y reinicia el estado de cierre de esa sesion.
@receiver(user_logged_in)
def iniciar(sender, request, user, **kwargs):
    ActividadSesion.objects.update_or_create(
        huella=huella(request.session.session_key),
        defaults={"usuario": user, "ultima_actividad": timezone.now(), "cerrada": False},
    )


# Marca el cierre voluntario para que el procesador no lo registre luego como expiracion.
@receiver(user_logged_out)
def cerrar(sender, request, **kwargs):
    if request and request.session.session_key:
        ActividadSesion.objects.filter(huella=huella(request.session.session_key)).update(cerrada=True)


# Bloquea el seguimiento y registra expiracion una sola vez; una sesion vencida nunca se renueva.
@transaction.atomic
def comprobar(clave, renovar=False):
    # Serializa peticiones del navegador y del comando para generar una sola expiracion.
    registro = ActividadSesion.objects.select_for_update().get(pk=clave)
    ahora = timezone.now()
    if not registro.cerrada and ahora >= vencimiento(registro):
        BitacoraAuditoria.objects.create(
            usuario_id=registro.usuario_id, accion="SESION_EXPIRADA",
            entidad="Sesion", id_registro=registro.usuario_id,
            detalle="Sesion cerrada por 15 minutos de inactividad.",
            valor_nuevo={"motivo": "inactividad", "limite_segundos": settings.SESSION_IDLE_TIMEOUT},
        )
        registro.cerrada = True
        registro.save(update_fields=["cerrada"])
    elif not registro.cerrada and renovar:
        registro.ultima_actividad = ahora
        registro.save(update_fields=["ultima_actividad"])
    return registro


# Verifica el vencimiento antes de atender solicitudes y evita almacenar paginas privadas en cache.
class InactividadMiddleware:
    # Inicializa InactividadMiddleware con los datos y opciones necesarios para esta instancia.
    def __init__(self, get_response):
        self.get_response = get_response

    # Rechaza sesiones vencidas antes de ejecutar la vista y renueva solo solicitudes aceptadas.
    def __call__(self, request):
        autenticado = request.user.is_authenticated
        if autenticado:
            clave = huella(request.session.session_key)
            # Compatibilidad con sesiones creadas antes de esta version.
            ActividadSesion.objects.get_or_create(
                huella=clave,
                defaults={"usuario": request.user, "ultima_actividad": timezone.now()},
            )
            registro = comprobar(clave)
            if registro.cerrada:
                logout(request)
                if request.path == reverse("actividad_sesion") or request.path.startswith("/api/"):
                    respuesta = JsonResponse({"expirada": True}, status=401)
                else:
                    respuesta = redirect(reverse("login") + "?sesion=expirada")
                add_never_cache_headers(respuesta)
                return respuesta
            request.actividad_sesion = registro
            # El HTML incluye el plazo validado para no ocultar la pantalla esperando otra consulta.
            request.sesion_restante = max(0, int((vencimiento(registro) - timezone.now()).total_seconds()))
        respuesta = self.get_response(request)
        # Solo solicitudes aceptadas; el sondeo de estado nunca renueva actividad.
        if autenticado:
            if request.user.is_authenticated and request.path != reverse("actividad_sesion") and respuesta.status_code < 400:
                comprobar(clave, renovar=True)
            add_never_cache_headers(respuesta)
        return respuesta


# GET consulta sin renovar; POST con CSRF renueva solo una sesion que todavia es valida.
@never_cache
@require_http_methods(["GET", "POST"])
def actividad(request):
    if not request.user.is_authenticated:
        return JsonResponse({"expirada": True}, status=401)
    registro = comprobar(huella(request.session.session_key), renovar=request.method == "POST")
    if registro.cerrada:
        logout(request)
        return JsonResponse({"expirada": True}, status=401)
    return JsonResponse({"expirada": False, "restante": max(0, (vencimiento(registro) - timezone.now()).total_seconds())})
