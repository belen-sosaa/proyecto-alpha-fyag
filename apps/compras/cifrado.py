"""Cifrado autenticado de campos bancarios; claves externas a la base de datos."""
from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models

PREFIJO = "fyag-bank:v1:"


# Construye el cifrador desde secretos externos; la primera clave escribe y las demas permiten rotacion.
def cifrador():
    claves = getattr(settings, "BANK_DATA_KEYS", ())
    if not claves:
        raise ImproperlyConfigured("Configura FYAG_BANK_DATA_KEYS antes de guardar o leer datos bancarios.")
    try:
        return MultiFernet([Fernet(clave.encode("ascii")) for clave in claves])
    except (ValueError, TypeError, UnicodeError):
        raise ImproperlyConfigured("FYAG_BANK_DATA_KEYS contiene una clave no válida.") from None


# Cifra valores no vacios con autenticacion; nunca guarda una copia en texto plano como respaldo.
def cifrar(valor):
    if valor is None or valor == "":
        return valor
    return PREFIJO + cifrador().encrypt(str(valor).encode("utf-8")).decode("ascii")


# Rechaza datos sin formato cifrado o alterados en lugar de mostrarlos silenciosamente.
def descifrar(valor):
    if valor is None or valor == "":
        return valor
    # Un valor plano no se acepta como alternativa: indicaria una migracion incompleta o datos inesperados.
    if not valor.startswith(PREFIJO):
        raise ImproperlyConfigured("Dato bancario sin cifrar: comprueba la migración de protección bancaria.")
    try:
        return cifrador().decrypt(valor[len(PREFIJO):].encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeError):
        raise ImproperlyConfigured("No se pudo descifrar el dato bancario. Verifica las claves y su integridad.") from None


# Intercepta lectura y escritura ORM para aplicar cifrado sin cambiar el uso habitual de los formularios.
class CifradoMixin:
    # Usa una columna de texto porque el token cifrado ocupa mas espacio que el valor original.
    def db_type(self, connection):
        return "text"

    # Descifra el valor al cargarlo desde SQL para que el formulario trabaje con su contenido original.
    def from_db_value(self, value, expression, connection):
        return descifrar(value)

    # Cifra el valor antes de enviarlo a SQL, incluidos los guardados realizados a traves del ORM.
    def get_prep_value(self, value):
        return cifrar(super().get_prep_value(value))


# Campo de texto con cifrado autenticado para informacion bancaria de longitud variable.
class TextoBancario(CifradoMixin, models.TextField):
    pass


# Conserva la validacion de longitud del formulario y almacena un token cifrado en SQL.
class CadenaBancaria(CifradoMixin, models.CharField):
    pass


# Conserva la validacion de correo electronico mientras cifra el dato almacenado.
class CorreoBancario(CifradoMixin, models.EmailField):
    pass
