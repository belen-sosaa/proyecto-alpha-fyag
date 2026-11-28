#!/usr/bin/env python
# Punto de entrada de Django para los comandos de la terminal.
import os
import sys


def main():
    # Carga la configuración del proyecto y ejecuta el comando indicado, como test o migrate.
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'logistica_fyag.settings')
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == '__main__':
    main()
