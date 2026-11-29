import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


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

    class Meta:
        db_table = "bodega_perfilusuario"
        verbose_name = "Perfil de usuario"
        verbose_name_plural = "Perfiles de usuario"

    def clean(self):
        try:
            self.rut = normalizar_rut(self.rut)
        except ValidationError as error:
            raise ValidationError({"rut": error}) from error

    def save(self, *args, **kwargs):
        self.clean()
        return super().save(*args, **kwargs)

    def __str__(self):
        return self.usuario.get_username()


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

    class Meta:
        ordering = ("apellidos", "nombres", "pk")
        constraints = [
            models.CheckConstraint(
                condition=models.Q(fecha_termino_contrato__gte=models.F("fecha_ingreso"))
                | models.Q(fecha_termino_contrato__isnull=True),
                name="rrhh_contrato_fechas_validas",
            ),
        ]

    def __str__(self):
        return f"{self.nombres} {self.apellidos}"


class Vacacion(models.Model):
    empleado = models.ForeignKey(Empleado, related_name="vacaciones", on_delete=models.PROTECT)
    desde = models.DateField()
    hasta = models.DateField()

    class Meta:
        ordering = ("-desde", "-pk")
        constraints = [
            models.CheckConstraint(
                condition=models.Q(hasta__gte=models.F("desde")),
                name="rrhh_vacacion_fechas_validas",
            ),
        ]
