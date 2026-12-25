import django.db.models.deletion
from django.db import migrations, models


def require_empty_pilot(apps, schema_editor):
    alias = schema_editor.connection.alias
    tables = {
        "catalogs": ("Direction", "OperationKind", "DocumentKind"),
        "activity": ("Work", "Request", "WorkDocument", "WorkEntry"),
        "documents": ("Document", "DocumentEntry"),
    }
    occupied = []
    for app, names in tables.items():
        for name in names:
            model = apps.get_model(app, name)
            if model.objects.using(alias).exists():
                occupied.append(name)
            for field in model._meta.local_many_to_many:
                through = field.remote_field.through
                if through.objects.using(alias).exists():
                    occupied.append(through._meta.db_table)
    if occupied:
        raise RuntimeError("P1 requires empty operational catalogs and records: " + ", ".join(sorted(set(occupied))))


class Migration(migrations.Migration):
    dependencies = [
        ("catalogs", "0005_equipment_activity_and_catalog_codes"),
        ("activity", "0002_departments"),
        ("documents", "0002_departments"),
    ]
    operations = [
        migrations.RunPython(require_empty_pilot, migrations.RunPython.noop),
        migrations.AddField(
            model_name="direction", name="allows_direct",
            field=models.BooleanField(default=False, verbose_name="Без дочерней операции"),
        ),
        migrations.AddField(
            model_name="operationkind", name="direction",
            field=models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="catalogs.direction", verbose_name="Направление"),
        ),
    ]
