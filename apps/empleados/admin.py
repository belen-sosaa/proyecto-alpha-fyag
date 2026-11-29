from django.contrib import admin

from .models import Empleado, PerfilUsuario, Vacacion


admin.site.register(Empleado)
admin.site.register(PerfilUsuario)
admin.site.register(Vacacion)
