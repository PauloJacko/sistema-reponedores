from django.db import migrations

class Migration(migrations.Migration):
    dependencies = [
        ("core", "0007_seed_regiones"),  # ajusta al último de tu app
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name="sucursal",
            name="uq_sucursal_cliente_nombre",
        ),
    ]