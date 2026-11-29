import os

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "logistica_fyag.settings_dev_local")
os.environ.setdefault("DJANGO_SECRET_KEY", "local-only-development-key")
os.environ.setdefault("DB_NAME", "unused-local-db")
os.environ.setdefault("DB_USER", "unused-local-user")
os.environ.setdefault("DB_PASSWORD", "unused-local-password")
os.environ.setdefault("DB_HOST", "127.0.0.1")
os.environ.setdefault("MONGO_URI", "mongodb://127.0.0.1:27017")
os.environ.setdefault("MONGO_DB_NAME", "fyag_dev_local")

import django

django.setup()

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import call_command
from django.utils import timezone

from apps.bodega.models import PerfilUsuario, normalizar_rut
from apps.cuentas import roles
from apps.empleados.models import Empleado


call_command("migrate", interactive=False, verbosity=0)

rut = normalizar_rut("11.111.111-1")
formatos_rut = (rut, "11.111.111-1")
user_model = get_user_model()
perfil = PerfilUsuario.objects.filter(rut__in=formatos_rut).select_related("usuario").first()
if perfil is not None:
    user = perfil.usuario
else:
    user = user_model.objects.filter(username__in=formatos_rut).first()
    if user is None:
        user = user_model(username=rut)

user.first_name = "Israel"
user.last_name = "Gerente"
user.email = "gerente@fyag.local"
user.is_staff = True
user.is_superuser = True
user.is_active = True
user.set_password("Pruebas2026*")
user.save()

perfil, _ = PerfilUsuario.objects.get_or_create(
    usuario=user,
    defaults={"rut": rut, "rol": roles.GERENTE},
)
if perfil.rut != rut or perfil.rol != roles.GERENTE:
    perfil.rut = rut
    perfil.rol = roles.GERENTE
    perfil.save(update_fields=["rut", "rol"])

grupo_gerente, _ = Group.objects.get_or_create(name=roles.GERENTE)
user.groups.add(grupo_gerente)

if not Empleado.objects.filter(rut__in=formatos_rut).exists():
    Empleado.objects.create(
        rut=rut,
        nombres=user.first_name,
        apellidos=user.last_name,
        cargo=roles.GERENTE,
        correo=user.email,
        fecha_ingreso=timezone.localdate(),
    )

print(f"OK -> Usuario listo: {rut} / Pruebas2026* | Rol: {roles.GERENTE}")
