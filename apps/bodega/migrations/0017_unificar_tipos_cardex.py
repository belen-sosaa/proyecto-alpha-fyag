from importlib import import_module

from django import VERSION as DJANGO_VERSION
from django.db import migrations, models


PARAMETRO_CONDICION = "condition" if DJANGO_VERSION >= (5, 1) else "check"
recrear_triggers_sqlite = import_module(
    "apps.bodega.migrations.0016_remove_movimientocardex_cardex_tipo_valido_and_more",
).recrear_triggers_sqlite


# Ordena los cambios de esquema y datos; las dependencias indican que migraciones deben existir antes.
class Migration(migrations.Migration):

    dependencies = [
        ("bodega", "0016_cardex_uso_interno"),
        ("bodega", "0016_remove_movimientocardex_cardex_tipo_valido_and_more"),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="movimientocardex",
            name="cardex_tipo_valido",
        ),
        migrations.AlterField(
            model_name="movimientocardex",
            name="tipo",
            field=models.CharField(
                choices=[
                    ("INGRESO", "Ingreso"),
                    ("DESPACHO", "Despacho"),
                    ("MERMA", "Merma"),
                    ("DEVOLUCION", "Devolución"),
                    ("AJUSTE", "Ajuste"),
                    ("REVERSA", "Reversa"),
                    ("USO_INTERNO", "Uso interno"),
                    ("CAMBIO", "Cambio de artículo"),
                ],
                max_length=15,
            ),
        ),
        migrations.AddConstraint(
            model_name="movimientocardex",
            constraint=models.CheckConstraint(
                name="cardex_tipo_valido",
                **{PARAMETRO_CONDICION: models.Q(
                    tipo__in=[
                        "INGRESO",
                        "DESPACHO",
                        "MERMA",
                        "DEVOLUCION",
                        "AJUSTE",
                        "REVERSA",
                        "USO_INTERNO",
                        "CAMBIO",
                    ]
                )},
            ),
        ),
        migrations.RunPython(recrear_triggers_sqlite, migrations.RunPython.noop),
    ]
