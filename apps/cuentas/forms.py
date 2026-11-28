from datetime import timedelta

from django import forms
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.forms import BaseUserCreationForm
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.utils import timezone

from apps.bodega.models import PerfilUsuario, normalizar_rut
from .roles import ROLES


MAX_INTENTOS_FALLIDOS = 5
DURACION_BLOQUEO = timedelta(minutes=15)


@transaction.atomic
def autenticar_rut(request, rut, password):
    # PostgreSQL bloquea el perfil hasta guardar el contador para que dos intentos simultáneos no se pisen.
    perfil = (
        PerfilUsuario.objects.select_related("usuario")
        .select_for_update(of=("self",))
        .filter(rut=rut)
        .first()
    )
    if perfil is None or not perfil.usuario.is_active or (
        perfil.bloqueado_hasta and perfil.bloqueado_hasta > timezone.now()
    ):
        # Se calcula un hash también en estos casos para reducir diferencias de tiempo en la respuesta.
        make_password(password)
        return None

    # El RUT identifica el perfil. Django verifica la contraseña contra la cuenta asociada.
    usuario = authenticate(request, username=perfil.usuario.get_username(), password=password)
    if usuario is not None and usuario.pk == perfil.usuario_id:
        if perfil.intentos_fallidos or perfil.bloqueado_hasta:
            perfil.intentos_fallidos = 0
            perfil.bloqueado_hasta = None
            perfil.save(update_fields=["intentos_fallidos", "bloqueado_hasta"])
        return usuario

    # Al vencer el bloqueo, el primer fallo comienza un nuevo conteo.
    intentos_previos = 0 if perfil.bloqueado_hasta else perfil.intentos_fallidos
    perfil.intentos_fallidos = intentos_previos + 1
    perfil.bloqueado_hasta = (
        timezone.now() + DURACION_BLOQUEO
        if perfil.intentos_fallidos >= MAX_INTENTOS_FALLIDOS
        else None
    )
    perfil.save(update_fields=["intentos_fallidos", "bloqueado_hasta"])
    return None


class AccesoRUTForm(forms.Form):
    rut = forms.CharField(label="RUT", max_length=12)
    password = forms.CharField(label="Contraseña", strip=False, widget=forms.PasswordInput)

    def __init__(self, request=None, *args, **kwargs):
        # Conserva la solicitud de inicio de sesión para pasarla al sistema de autenticación de
        # Django.
        super().__init__(*args, **kwargs)
        self.request = request
        self.usuario = None

    def clean_rut(self):
        # Todos los formatos válidos terminan en el mismo RUT y comparten el contador.
        return normalizar_rut(self.cleaned_data["rut"])

    def clean(self):
        # Intenta autenticar solo cuando el formulario ya tiene un RUT válido y una contraseña.
        datos = super().clean()
        rut = datos.get("rut")
        password = datos.get("password")
        if rut and password:
            self.usuario = autenticar_rut(self.request, rut, password)
            if self.usuario is None:
                # El mismo mensaje cubre credenciales inválidas, cuentas inactivas y bloqueos.
                raise forms.ValidationError("RUT o contraseña incorrectos, o cuenta inactiva.")
        return datos

    def get_user(self):
        # LoginView toma este usuario una vez que el formulario pasó la validación.
        return self.usuario


class AltaUsuarioForm(BaseUserCreationForm):
    rut = forms.CharField(label="RUT", max_length=12)
    first_name = forms.CharField(label="Nombres", max_length=150)
    last_name = forms.CharField(label="Apellidos", max_length=150)
    rol = forms.ChoiceField(choices=[("", "Selecciona un rol"), *((rol, rol) for rol in ROLES)])
    field_order = ["rut", "first_name", "last_name", "rol", "password1", "password2"]

    class Meta:
        model = get_user_model()
        fields = ("first_name", "last_name")

    @staticmethod
    def rut_en_uso(rut):
        # Revisa el perfil y el nombre de acceso para evitar duplicados, incluso en cuentas antiguas
        # sin perfil.
        return PerfilUsuario.objects.filter(rut=rut).exists() or get_user_model().objects.filter(username=rut).exists()

    def clean_rut(self):
        # Normaliza el RUT y lo prepara como identificador interno de la cuenta nueva.
        rut = normalizar_rut(self.cleaned_data["rut"])
        if self.rut_en_uso(rut):
            raise forms.ValidationError("Ya existe una cuenta con ese RUT.")
        self.instance.username = rut
        return rut
