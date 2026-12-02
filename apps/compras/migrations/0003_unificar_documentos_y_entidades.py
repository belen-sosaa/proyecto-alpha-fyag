from django.db import migrations


# Ordena los cambios de esquema y datos; las dependencias indican que migraciones deben existir antes.
class Migration(migrations.Migration):
    dependencies = [
        ("compras", "0002_detallefactura_precio_lista_and_more"),
        ("compras", "0002_entidadcomercial_banco_entidadcomercial_ciudad_and_more"),
    ]

    operations = []
