from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True
    dependencies = [("activity", "0002_organization_external_id")]
    operations = [
        migrations.CreateModel(
            name="PersonnelImport",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("source_date", models.DateField("Дата выгрузки")),
                ("accepted_at", models.DateTimeField("Время приёма", auto_now_add=True)),
                ("employee_count", models.PositiveIntegerField("Количество сотрудников")),
            ],
            options={
                "verbose_name": "кадровая выгрузка",
                "verbose_name_plural": "Кадровые выгрузки",
                "ordering": ["-accepted_at", "-pk"],
                "constraints": [models.CheckConstraint(condition=models.Q(employee_count__gt=0), name="personnel_import_nonempty")],
            },
        ),
        migrations.CreateModel(
            name="Employee",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("employee_guid", models.UUIDField("GUID 1С")),
                ("personnel_number", models.CharField("Табельный номер", max_length=64)),
                ("full_name", models.CharField("ФИО", max_length=255)),
                ("position_name", models.CharField("Должность", max_length=255, blank=True)),
                ("department_name", models.CharField("Подразделение", max_length=255, blank=True)),
                ("organization", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="activity.organization", verbose_name="Организация")),
                ("last_seen_import", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="personnel.personnelimport", verbose_name="Последняя выгрузка")),
            ],
            options={
                "verbose_name": "сотрудник", "verbose_name_plural": "Сотрудники",
                "ordering": ["full_name", "pk"],
                "constraints": [
                    models.UniqueConstraint(fields=("organization", "personnel_number"), name="personnel_org_number_unique"),
                    models.CheckConstraint(condition=~models.Q(personnel_number="") & ~models.Q(full_name=""), name="personnel_employee_required"),
                ],
            },
        ),
    ]
