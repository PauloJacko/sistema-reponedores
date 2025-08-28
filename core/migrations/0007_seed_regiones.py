from django.db import migrations

def seed_regiones(apps, schema_editor):
    Region = apps.get_model("core", "Region")
    data = [
        # (nombre, codigo, ordinal)
        ("Región de Tarapacá", "I", 1),
        ("Región de Antofagasta", "II", 2),
        ("Región de Atacama", "III", 3),
        ("Región de Coquimbo", "IV", 4),
        ("Región de Valparaíso", "V", 5),
        ("Región del Libertador General Bernardo O'Higgins", "VI", 6),
        ("Región del Maule", "VII", 7),
        ("Región del Biobío", "VIII", 8),
        ("Región de La Araucanía", "IX", 9),
        ("Región de Los Lagos", "X", 10),
        ("Región Aysén del Gral. Carlos Ibáñez del Campo", "XI", 11),
        ("Región de Magallanes y de la Antártica Chilena", "XII", 12),
        ("Región Metropolitana de Santiago", "RM", 13),
        ("Región de Los Ríos", "XIV", 14),
        ("Región de Arica y Parinacota", "XV", 15),
        ("Región de Ñuble", "XVI", 16),
    ]
    for nombre, codigo, ordinal in data:
        Region.objects.update_or_create(
            ordinal=ordinal,
            defaults={"nombre": nombre, "codigo": codigo},
        )

def unseed_regiones(apps, schema_editor):
    Region = apps.get_model("core", "Region")
    Region.objects.filter(ordinal__in=range(1, 17)).delete()

class Migration(migrations.Migration):
    dependencies = [
        ("core", "0006_unidad_cantidad"),
    ]
    operations = [
        migrations.RunPython(seed_regiones, unseed_regiones),
    ]