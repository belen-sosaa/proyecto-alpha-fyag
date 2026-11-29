from django.contrib.auth.views import LoginView
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.csrf import csrf_failure
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from apps.bodega.models import PerfilUsuario
from apps.cuentas.forms import AccesoRUTForm, FotoPerfilForm


class AccesoView(LoginView):
    # Django crea la sesión y gestiona la redirección. El formulario propio resuelve el acceso por RUT.
    template_name = "cuentas/login.html"
    authentication_form = AccesoRUTForm


@never_cache
def fallo_csrf(request, reason=""):
    if request.method != "POST" or not request.resolver_match or request.resolver_match.url_name != "login":
        return csrf_failure(request, reason=reason)

    destino = request.POST.get("next", "")
    if not url_has_allowed_host_and_scheme(destino, {request.get_host()}, require_https=request.is_secure()):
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
