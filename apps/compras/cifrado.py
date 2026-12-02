"""Cifrado autenticado de campos bancarios; claves externas a la base de datos."""
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models

PREFIJO = "fyag-bank:v1:"


def cifrador():
    claves = getattr(settings, "BANK_DATA_KEYS", ())
    if not claves:
        raise ImproperlyConfigured("Configura FYAG_BANK_DATA_KEYS antes de guardar o leer datos bancarios.")
    try:
        return MultiFernet([Fernet(clave.encode("ascii")) for clave in claves])
    except (ValueError, TypeError, UnicodeError):
        raise ImproperlyConfigured("FYAG_BANK_DATA_KEYS contiene una clave no válida.") from None


def cifrar(valor):
    if valor is None or valor == "":
        return valor
    return PREFIJO + cifrador().encrypt(str(valor).encode("utf-8")).decode("ascii")


def descifrar(valor):
    if valor is None or valor == "":
        return valor
    if not valor.startswith(PREFIJO):
        raise ImproperlyConfigured("Dato bancario sin cifrar: comprueba la migración de protección bancaria.")
    try:
        return cifrador().decrypt(valor[len(PREFIJO):].encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeError):
        raise ImproperlyConfigured("No se pudo descifrar el dato bancario. Verifica las claves y su integridad.") from None


class CifradoMixin:
    def db_type(self, connection):
        return "text"

    def from_db_value(self, value, expression, connection):
        return descifrar(value)

    def get_prep_value(self, value):
        return cifrar(super().get_prep_value(value))


class TextoBancario(CifradoMixin, models.TextField):
    pass


class CadenaBancaria(CifradoMixin, models.CharField):
    pass


class CorreoBancario(CifradoMixin, models.EmailField):
    pass
