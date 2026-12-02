from django.contrib import admin
from apps.empleados.roles import puede
from .models import EntidadComercial


@admin.register(EntidadComercial)
class EntidadComercialAdmin(admin.ModelAdmin):
    def has_module_permission(self, request):
        return puede(request.user, "gestionar_entidades") and super().has_module_permission(request)

    def has_view_permission(self, request, obj=None):
        return puede(request.user, "gestionar_entidades") and super().has_view_permission(request, obj)

    def has_add_permission(self, request):
        return puede(request.user, "gestionar_entidades") and super().has_add_permission(request)

    def has_change_permission(self, request, obj=None):
        return puede(request.user, "gestionar_entidades") and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return puede(request.user, "gestionar_entidades") and super().has_delete_permission(request, obj)
