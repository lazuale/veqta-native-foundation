import uuid

from django.db import migrations, models


def normalize_equipment(apps, schema_editor):
    Equipment = apps.get_model("catalogs", "Equipment")
    qs = Equipment.objects.using(schema_editor.connection.alias)
    incomplete = models.Q(organization__isnull=True) | models.Q(department__isnull=True)
    qs.filter(incomplete, is_active=True).update(is_active=False)
    qs.filter(
        last_seen_import__isnull=False,
        organization__isnull=False,
        department__isnull=False,
        is_active=False,
    ).update(is_active=True)


class Migration(migrations.Migration):
    dependencies = [("catalogs", "0004_remove_site")]
    operations = [
        migrations.RunPython(normalize_equipment),
        migrations.AddConstraint(
            model_name="equipment",
            constraint=models.CheckConstraint(
                condition=models.Q(is_active=False)
                | models.Q(organization__isnull=False, department__isnull=False),
                name="equipment_active_assignment",
            ),
        ),
        *[
            migrations.AlterField(
                model_name=name,
                name="code",
                field=models.CharField(
                    default=uuid.uuid4,
                    editable=False,
                    max_length=64,
                    unique=True,
                    verbose_name="Код",
                ),
            )
            for name in ("direction", "operationkind", "documentkind", "workwearitem")
        ],
    ]
