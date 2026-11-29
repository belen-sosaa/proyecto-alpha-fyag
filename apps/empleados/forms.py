from datetime import timedelta
from pathlib import Path

from django import forms
from django.contrib.auth import authenticate
from django.contrib.auth.hashers import make_password
from django.db import transaction
from django.utils import timezone

from .models import Empleado, PerfilUsuario, Vacacion, normalizar_rut


MAX_INTENTOS_FALLIDOS = 5
DURACION_BLOQUEO = timedelta(minutes=15)


@transaction.atomic
def autenticar_rut(request, rut, password):
    perfil = (
        PerfilUsuario.objects.select_related("usuario")
        .select_for_update(of=("self",))
        .filter(rut=rut)
        .first()
    )
    if perfil is None or (
        perfil.bloqueado_hasta and perfil.bloqueado_hasta > timezone.now()
    ):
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


class AccesoRUTForm(forms.Form):
    rut = forms.CharField(label="RUT", max_length=12)
    password = forms.CharField(label="Contraseña", strip=False, widget=forms.PasswordInput)

    def __init__(self, request=None, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.request = request
        self.usuario = None

    def clean_rut(self):
        return normalizar_rut(self.cleaned_data["rut"])

    def clean(self):
        datos = super().clean()
        rut = datos.get("rut")
        password = datos.get("password")
        if rut and password:
            self.usuario = autenticar_rut(self.request, rut, password)
            if self.usuario is None:
                raise forms.ValidationError("RUT o contraseña incorrectos, o cuenta inactiva.")
        return datos

    def get_user(self):
        return self.usuario


class FotoPerfilForm(forms.ModelForm):
    MAX_TAMANO = 2 * 1024 * 1024
    FORMATOS = {
        ".jpg": "JPEG",
        ".jpeg": "JPEG",
        ".png": "PNG",
        ".webp": "WEBP",
    }

    class Meta:
        model = PerfilUsuario
        fields = ("foto_perfil",)
        widgets = {
            "foto_perfil": forms.FileInput(attrs={
                "accept": ".jpg,.jpeg,.png,.webp,image/jpeg,image/png,image/webp",
            }),
        }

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


class EmpleadoForm(forms.ModelForm):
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

    def clean_rut(self):
        return normalizar_rut(self.cleaned_data["rut"])

    def clean(self):
        datos = super().clean()
        ingreso = datos.get("fecha_ingreso")
        termino = datos.get("fecha_termino_contrato")
        if ingreso and termino and termino < ingreso:
            self.add_error("fecha_termino_contrato", "El término debe ser igual o posterior a la fecha de ingreso.")
        return datos


class VacacionForm(forms.ModelForm):
    class Meta:
        model = Vacacion
        fields = ("desde", "hasta")
        widgets = {
            campo: forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})
            for campo in ("desde", "hasta")
        }

    def clean(self):
        datos = super().clean()
        desde = datos.get("desde")
        hasta = datos.get("hasta")
        if desde and hasta and hasta < desde:
            self.add_error("hasta", "La fecha de término debe ser igual o posterior al inicio.")
        return datos
