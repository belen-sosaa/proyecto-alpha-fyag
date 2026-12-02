from datetime import timedelta
from pathlib import Path

from django import forms
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.models import Group
from django.contrib.auth.password_validation import validate_password, password_validators_help_text_html
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.utils import timezone
from django.utils.html import format_html

from .models import Empleado, PerfilUsuario, normalizar_rut
from .roles import ROLES, ADMIN_GENERAL_LEGADO, rol_principal


MAX_INTENTOS_FALLIDOS = 5
DURACION_BLOQUEO = timedelta(minutes=15)


# Relaciona RUT y cuenta de acceso, rechazando credenciales o fichas de empleado inactivas.
@transaction.atomic
def autenticar_rut(request, rut, password):
    empleado = Empleado.objects.select_for_update().filter(rut=rut).first()
    empleado_inactivo = empleado is not None and not empleado.activo
    perfil = (
        PerfilUsuario.objects.select_related("usuario")
        .select_for_update(of=("self",))
        .filter(rut=rut)
        .first()
    )
    if perfil is None or (
        empleado_inactivo
        or (perfil.bloqueado_hasta and perfil.bloqueado_hasta > timezone.now())
    ):
        if perfil and empleado_inactivo and perfil.usuario.is_active:
            perfil.usuario.is_active = False
            perfil.usuario.save(update_fields=["is_active"])
        make_password(password)
        return None

    usuario = authenticate(request, username=perfil.usuario.get_username(), password=password)
    if usuario is not None and usuario.pk == perfil.usuario_id:
        if perfil.intentos_fallidos or perfil.bloqueado_hasta:
            perfil.intentos_fallidos = 0
            perfil.bloqueado_hasta = None
            perfil.save(update_fields=["intentos_fallidos", "bloqueado_hasta"])
        return usuario

    intentos_previos = 0 if perfil.bloqueado_hasta else perfil.intentos_fallidos
    perfil.intentos_fallidos = intentos_previos + 1
    perfil.bloqueado_hasta = (
        timezone.now() + DURACION_BLOQUEO
        if perfil.intentos_fallidos >= MAX_INTENTOS_FALLIDOS
        else None
    )
    perfil.save(update_fields=["intentos_fallidos", "bloqueado_hasta"])
    return None


# Define los campos y validaciones que se aceptan en AccesoRUTForm.
class AccesoRUTForm(forms.Form):
    rut = forms.CharField(label="RUT", max_length=12)
    password = forms.CharField(label="Contraseña", strip=False, widget=forms.PasswordInput)

    # Inicializa AccesoRUTForm con los datos y opciones necesarios para esta instancia.
    def __init__(self, request=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.request = request
        self.usuario = None

    # Normaliza y valida el identificador tributario antes de usarlo en la ficha.
    def clean_rut(self):
        return normalizar_rut(self.cleaned_data["rut"])

    # Valida la coherencia entre los campos antes de aceptar los datos de AccesoRUTForm.
    def clean(self):
        datos = super().clean()
        rut = datos.get("rut")
        password = datos.get("password")
        if rut and password:
            self.usuario = autenticar_rut(self.request, rut, password)
            if self.usuario is None:
                raise forms.ValidationError("RUT o contraseña incorrectos, o cuenta inactiva.")
        return datos

    # Entrega a Django la cuenta autenticada por el formulario de acceso.
    def get_user(self):
        return self.usuario


# Define los campos y validaciones que se aceptan en FotoPerfilForm.
class FotoPerfilForm(forms.ModelForm):
    MAX_TAMANO = 2 * 1024 * 1024
    FORMATOS = {
        ".jpg": "JPEG",
        ".jpeg": "JPEG",
        ".png": "PNG",
        ".webp": "WEBP",
    }

    # Declara las opciones que Django usa para construir el modelo o formulario de FotoPerfilForm.
    class Meta:
        model = PerfilUsuario
        fields = ("foto_perfil",)
        widgets = {
            "foto_perfil": forms.FileInput(attrs={
                "accept": ".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp",
            }),
        }

    # Valida formato y tamano de la imagen antes de permitir su almacenamiento.
    def clean_foto_perfil(self):
        archivo = self.cleaned_data.get("foto_perfil")
        if not archivo or not hasattr(archivo, "image"):
            return archivo
        if archivo.size > self.MAX_TAMANO:
            raise forms.ValidationError("La foto no puede superar 2 MB.")

        extension = Path(archivo.name).suffix.lower()
        formato = self.FORMATOS.get(extension)
        if formato is None or archivo.image.format != formato:
            raise forms.ValidationError("La foto debe ser JPG, PNG o WEBP válido.")
        return archivo


# Define los campos y validaciones que se aceptan en EmpleadoForm.
class EmpleadoForm(forms.ModelForm):
    rol = forms.ChoiceField(label="Rol de acceso", choices=[(rol, rol) for rol in ROLES])
    password = forms.CharField(
        label="Contraseña inicial", strip=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    # Inicializa EmpleadoForm con los datos y opciones necesarios para esta instancia.
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["rut"].widget.attrs.update({
            "id": "rut", "placeholder": "12.345.678-5", "maxlength": "12",
        })
        self.fields["password"].help_text = password_validators_help_text_html()
        self.rut_original = self.instance.rut if self.instance.pk else None
        self.perfil = PerfilUsuario.objects.select_related("usuario").filter(
            rut=self.rut_original,
        ).first() if self.rut_original else None
        if self.perfil:
            self.fields["rol"].initial = rol_principal(self.perfil.usuario)
            self.fields["password"].required = False
            self.fields["password"].label = "Nueva contraseña"
            self.fields["password"].help_text = format_html(
                "Dejar en blanco para no cambiarla. {}", self.fields["password"].help_text,
            )

    def guardar_acceso(self, empleado):
        """Se ejecuta dentro de la transacción de la ficha de RRHH."""
        if self.perfil:
            perfil = PerfilUsuario.objects.select_for_update().get(pk=self.perfil.pk)
            usuario = get_user_model().objects.select_for_update().get(pk=perfil.usuario_id)
            perfil.rut = empleado.rut
            perfil.save(update_fields=["rut"])
        else:
            usuario = get_user_model().objects.create_user(
                username=empleado.rut, password=self.cleaned_data["password"],
                first_name=empleado.nombres, last_name=empleado.apellidos, email=empleado.correo,
                is_active=empleado.activo,
            )
            PerfilUsuario.objects.create(usuario=usuario, rut=normalizar_rut(empleado.rut))
        if usuario.is_active != empleado.activo:
            usuario.is_active = empleado.activo
            usuario.save(update_fields=["is_active"])
        if self.perfil and self.cleaned_data.get("password"):
            usuario.set_password(self.cleaned_data["password"])
            usuario.save(update_fields=["password"])
        grupo, _ = Group.objects.get_or_create(name=self.cleaned_data["rol"])
        usuario.groups.remove(*usuario.groups.filter(name__in=(*ROLES, ADMIN_GENERAL_LEGADO)))
        usuario.groups.add(grupo)

    # Declara las opciones que Django usa para construir el modelo o formulario de EmpleadoForm.
    class Meta:
        model = Empleado
        fields = (
            "rut", "nombres", "apellidos", "cargo", "correo", "telefono",
            "fecha_ingreso", "tipo_contrato", "fecha_termino_contrato", "activo",
        )
        widgets = {
            campo: forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})
            for campo in ("fecha_ingreso", "fecha_termino_contrato")
        }

    # Normaliza y valida el identificador tributario antes de usarlo en la ficha.
    def clean_rut(self):
        return normalizar_rut(self.cleaned_data["rut"])

    # Valida la coherencia entre los campos antes de aceptar los datos de EmpleadoForm.
    def clean(self):
        datos = super().clean()
        rut = datos.get("rut")
        perfiles = PerfilUsuario.objects.filter(rut=rut)
        if self.perfil:
            perfiles = perfiles.exclude(pk=self.perfil.pk)
        if rut and perfiles.exists():
            self.add_error("rut", "Ya existe otra cuenta con ese RUT.")
        if rut and not self.perfil and get_user_model().objects.filter(username=rut).exists():
            self.add_error("rut", "Ya existe un usuario con ese RUT como nombre de acceso.")
        password = datos.get("password")
        if password:
            usuario = get_user_model()(
                username=rut or "", first_name=datos.get("nombres", ""),
                last_name=datos.get("apellidos", ""), email=datos.get("correo", ""),
            )
            try:
                validate_password(password, user=usuario)
            except forms.ValidationError:
                self.add_error(
                    "password",
                    "Elige una contraseña que cumpla todos los requisitos indicados debajo del campo.",
                )
        ingreso = datos.get("fecha_ingreso")
        termino = datos.get("fecha_termino_contrato")
        if ingreso and termino and termino < ingreso:
            self.add_error("fecha_termino_contrato", "El término debe ser igual o posterior a la fecha de ingreso.")
        return datos
