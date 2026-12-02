from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin

from apps.bodega.models import BitacoraAuditoria

from .models import Empleado, PerfilUsuario


admin.site.register(Empleado)
admin.site.register(PerfilUsuario)
# Configura la administracion del modelo y las restricciones de sus operaciones.
class UsuarioAdmin(UserAdmin):
    # Compara los grupos antes y despues del guardado administrativo para auditar cambios de rol.
    def save_related(self, request, form, formsets, change):
        usuario = form.instance
        anteriores = list(usuario.groups.order_by("name").values_list("name", flat=True))
        super().save_related(request, form, formsets, change)
        nuevos = list(usuario.groups.order_by("name").values_list("name", flat=True))
        if anteriores != nuevos:
            BitacoraAuditoria.objects.create(
                usuario=request.user,
                accion="CAMBIO_ROL",
                entidad="Usuario",
                id_registro=usuario.pk,
                valor_anterior={"roles": anteriores},
                valor_nuevo={"roles": nuevos},
                detalle=(
                    f"Roles de {usuario.get_username()}: "
                    f"{', '.join(anteriores) or 'Sin rol'} → {', '.join(nuevos) or 'Sin rol'}."
                ),
            )


admin.site.unregister(get_user_model())
admin.site.register(get_user_model(), UsuarioAdmin)
