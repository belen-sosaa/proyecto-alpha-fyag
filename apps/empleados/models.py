import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


# Limpia el formato del RUT y verifica su digito para comparar identificadores equivalentes.
def normalizar_rut(valor):
    valor = valor.strip().upper()

    if re.fullmatch(r"[1-9][0-9]{0,2}(?:\.[0-9]{3}){1,2}-[0-9K]", valor):
        valor = valor.replace(".", "")

    partes = re.fullmatch(r"([1-9][0-9]{0,7})-?([0-9K])", valor)
    if partes:
        numero, digito = partes.groups()
        suma = sum(
            int(cifra) * (indice % 6 + 2)
            for indice, cifra in enumerate(reversed(numero))
        )
        if digito == "0123456789K"[(11 - suma % 11) % 11]:
            return f"{numero}-{digito}"
    raise ValidationError("Ingresa un RUT válido.")


# Asocia la cuenta Django con el RUT y los datos de perfil visibles en la aplicacion.
class PerfilUsuario(models.Model):
    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
    )
    rut = models.CharField("RUT", max_length=12, unique=True)
    foto_perfil = models.ImageField(upload_to="perfiles/", null=True, blank=True)
    rol = models.CharField(max_length=20, blank=True, editable=False)
    intentos_fallidos = models.PositiveSmallIntegerField(default=0, editable=False)
    bloqueado_hasta = models.DateTimeField(blank=True, editable=False, null=True)

    # Declara las opciones que Django usa para construir el modelo o formulario de PerfilUsuario.
    class Meta:
        db_table = "bodega_perfilusuario"
        verbose_name = "Perfil de usuario"
        verbose_name_plural = "Perfiles de usuario"

    # Valida la coherencia entre los campos antes de aceptar los datos de PerfilUsuario.
    def clean(self):
        try:
            self.rut = normalizar_rut(self.rut)
        except ValidationError as error:
            raise ValidationError({"rut": error}) from error

    # Normaliza el RUT antes de persistir la asociacion entre ficha y cuenta.
    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)

    # Devuelve la etiqueta legible del registro para listados y selectores de Django.
    def __str__(self):
        return self.usuario.get_username()


# Ficha laboral independiente de la cuenta de autenticacion y de sus grupos de acceso.
class Empleado(models.Model):
    rut = models.CharField("RUT", max_length=12, unique=True)
    nombres = models.CharField(max_length=120)
    apellidos = models.CharField(max_length=120)
    cargo = models.CharField(max_length=120)
    correo = models.EmailField("correo laboral", blank=True)
    telefono = models.CharField("teléfono", max_length=30, blank=True)
    fecha_ingreso = models.DateField()
    tipo_contrato = models.CharField("tipo de contrato", max_length=100, blank=True)
    fecha_termino_contrato = models.DateField("término del contrato", null=True, blank=True)
    activo = models.BooleanField(default=True)

    # Declara las opciones que Django usa para construir el modelo o formulario de Empleado.
    class Meta:
        ordering = ("apellidos", "nombres", "pk")
        constraints = [
            models.CheckConstraint(
                condition=models.Q(fecha_termino_contrato__gte=models.F("fecha_ingreso"))
                | models.Q(fecha_termino_contrato__isnull=True),
                name="rrhh_contrato_fechas_validas",
            ),
        ]

    # Devuelve la etiqueta legible del registro para listados y selectores de Django.
    def __str__(self):
        return f"{self.nombres} {self.apellidos}"


# Conserva la huella y ultima actividad necesarias para invalidar sesiones sin guardar sus tokens.
class ActividadSesion(models.Model):
    huella = models.CharField(max_length=64, primary_key=True)
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    ultima_actividad = models.DateTimeField(db_index=True)
    cerrada = models.BooleanField(default=False)
