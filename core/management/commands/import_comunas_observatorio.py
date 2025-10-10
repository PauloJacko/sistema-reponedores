#core/management/commands/import_comunas_observatorio.py
import csv
import unicodedata
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from core.models import Region, Comuna

def norm(s: str) -> str:
    """normaliza claves: minúsculas, sin tildes, sin espacios dobles"""
    s = (s or "").strip().lower()
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
    s = s.replace("  ", " ")
    return s

class Command(BaseCommand):
    help = "Importa comunas desde el CSV del Observatorio Logístico (SUBDERE)."

    def add_arguments(self, parser):
        parser.add_argument("csv_path", type=str, help="Ruta al CSV descargado")

    @transaction.atomic
    def handle(self, *args, **opts):
        path = opts["csv_path"]
        try:
            with open(path, encoding="utf-8-sig") as f:
                reader = csv.reader(f)
                headers = next(reader)
        except FileNotFoundError:
            raise CommandError(f"No se encontró el archivo: {path}")

        # Mapeo flexible de columnas
        keys = [norm(h) for h in headers]
        try:
            idx_region = keys.index("codigo region")
            idx_nom_com = keys.index("nombre comuna")
        except ValueError as e:
            raise CommandError(
                "El CSV debe contener columnas 'Código Región' y 'Nombre Comuna'. "
                f"Encabezados leídos: {headers}"
            )

        created, updated, skipped = 0, 0, 0

        # Reabre para iterar todo
        with open(path, encoding="utf-8-sig") as f:
            reader = csv.reader(f)
            next(reader)  # skip header
            for row in reader:
                try:
                    cod_region = int(row[idx_region])
                except (ValueError, TypeError):
                    skipped += 1
                    continue
                nombre_comuna = (row[idx_nom_com] or "").strip()
                if not nombre_comuna:
                    skipped += 1
                    continue

                region = Region.objects.filter(ordinal=cod_region).first()
                if not region:
                    skipped += 1
                    continue

                obj, was_created = Comuna.objects.update_or_create(
                    region=region,
                    nombre=nombre_comuna,
                    defaults={},
                )
                if was_created:
                    created += 1
                else:
                    updated += 1

        self.stdout.write(self.style.SUCCESS(
            f"Comunas importadas. Creadas: {created}, Actualizadas: {updated}, Omitidas: {skipped}"
        ))
