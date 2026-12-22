import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def guard_legacy(apps, schema_editor):
    """Допуск A03.1: не удалять старые реквизиты непустого справочника."""
    for name in ("Employee", "PersonnelImport"):
        if apps.get_model("catalogs", name).objects.exists():
            raise RuntimeError("Catalog migration requires an empty legacy personnel catalog.")


def guard_reverse(apps, schema_editor):
    for name in ("Employee", "CatalogImport", "Department", "Position", "Equipment"):
        if apps.get_model("catalogs", name).objects.exists():
            raise RuntimeError("Restore a qualified backup instead of dropping populated catalogs.")


def imported_fields():
    return [
        ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
        ("external_id", models.UUIDField("GUID 1С", null=True, blank=True, unique=True)),
        ("name", models.CharField("Наименование", max_length=255)),
        ("is_active", models.BooleanField("Активно", default=True)),
        ("last_seen_import", models.ForeignKey(to="catalogs.catalogimport", on_delete=django.db.models.deletion.PROTECT, null=True, blank=True, verbose_name="Последняя выгрузка")),
    ]


def optional_fk(target, label):
    return models.ForeignKey(to=target, on_delete=django.db.models.deletion.PROTECT, null=True, blank=True, verbose_name=label)


class Migration(migrations.Migration):
    dependencies = [
        ("catalogs", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.RunPython(guard_legacy, migrations.RunPython.noop),
        migrations.RenameModel(old_name="PersonnelImport", new_name="CatalogImport"),
        migrations.AlterModelOptions(name="catalogimport", options={
            "verbose_name": "импорт справочников",
            "verbose_name_plural": "История импорта",
            "ordering": ["-accepted_at", "-pk"],
            "permissions": [("import_catalogs", "Может принимать справочники 1С")],
        }),
        migrations.AddField(model_name="catalogimport", name="accepted_by", field=optional_fk(settings.AUTH_USER_MODEL, "Кем принят")),
        migrations.AddField(model_name="catalogimport", name="manifest", field=models.JSONField("Файлы и итоги", default=dict, blank=True)),
        migrations.AddField(model_name="organization", name="last_seen_import", field=optional_fk("catalogs.catalogimport", "Последняя выгрузка")),
        migrations.CreateModel(name="Position", fields=imported_fields(), options={
            "ordering": ["name", "pk"], "verbose_name": "должность", "verbose_name_plural": "Должности",
        }),
        migrations.CreateModel(name="Department", fields=imported_fields()+[
            ("code", models.CharField("Код", max_length=64, blank=True)),
            ("parent", optional_fk("catalogs.department", "Родитель")),
            ("organizations", models.ManyToManyField(to="catalogs.organization", blank=True, verbose_name="Организации")),
        ], options={
            "ordering": ["name", "pk"], "verbose_name": "подразделение", "verbose_name_plural": "Подразделения",
        }),
        migrations.CreateModel(name="Equipment", fields=imported_fields()+[
            ("type_name", models.CharField("Вид техники", max_length=255, blank=True)),
            ("gov_number", models.CharField("Госномер", max_length=64, blank=True)),
            ("inv_number", models.CharField("Инвентарный номер", max_length=64, blank=True)),
            ("organization", optional_fk("catalogs.organization", "Организация")),
            ("department", optional_fk("catalogs.department", "Подразделение")),
        ], options={
            "ordering": ["name", "pk"], "verbose_name": "единица техники", "verbose_name_plural": "Техника и оборудование",
        }),
        migrations.AlterField(model_name="employee", name="employee_guid", field=models.UUIDField("GUID 1С", null=True, blank=True, unique=True)),
        migrations.AlterField(model_name="employee", name="last_seen_import", field=optional_fk("catalogs.catalogimport", "Последняя выгрузка")),
        migrations.RemoveField(model_name="employee", name="position_name"),
        migrations.RemoveField(model_name="employee", name="department_name"),
        migrations.AddField(model_name="employee", name="position", field=optional_fk("catalogs.position", "Должность")),
        migrations.AddField(model_name="employee", name="department", field=optional_fk("catalogs.department", "Подразделение")),
        migrations.AddField(model_name="employee", name="schedule", field=models.CharField("График", max_length=255, blank=True)),
        migrations.AddField(model_name="employee", name="is_active", field=models.BooleanField("Активен", default=True)),
        migrations.RunPython(migrations.RunPython.noop, guard_reverse),
    ]
