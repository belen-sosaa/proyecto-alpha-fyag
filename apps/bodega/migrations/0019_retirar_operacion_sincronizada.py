from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("bodega", "0018_reconciliar_operaciones"),
    ]

    operations = [
        # Django deja de usar esta tabla. Se conserva el historial de sincronización en PostgreSQL.
        migrations.SeparateDatabaseAndState(
            state_operations=[migrations.DeleteModel(name="OperacionSincronizada")],
        ),
    ]
