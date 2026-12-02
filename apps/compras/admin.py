from django.contrib import admin
from apps.empleados.roles import puede
from .models import EntidadComercial


# Configura la administracion del modelo y las restricciones de sus operaciones.
@admin.register(EntidadComercial)
class EntidadComercialAdmin(admin.ModelAdmin):
    # Aplica la autorizacion de esta operacion tambien al acceso directo desde Django Admin.
    def has_module_permission(self, request):
        return puede(request.user, "gestionar_entidades") and super().has_module_permission(request)

    # Aplica la autorizacion de esta operacion tambien al acceso directo desde Django Admin.
    def has_view_permission(self, request, obj=None):
        return puede(request.user, "gestionar_entidades") and super().has_view_permission(request, obj)

    # Aplica la autorizacion de esta operacion tambien al acceso directo desde Django Admin.
    def has_add_permission(self, request):
        return puede(request.user, "gestionar_entidades") and super().has_add_permission(request)

    # Aplica la autorizacion de esta operacion tambien al acceso directo desde Django Admin.
    def has_change_permission(self, request, obj=None):
        return puede(request.user, "gestionar_entidades") and super().has_change_permission(request, obj)

    # Aplica la autorizacion de esta operacion tambien al acceso directo desde Django Admin.
    def has_delete_permission(self, request, obj=None):
        return puede(request.user, "gestionar_entidades") and super().has_delete_permission(request, obj)
