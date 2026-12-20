import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [
        migrations.CreateModel(
            name='Direction',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('code', models.CharField(max_length=64, unique=True, verbose_name='Код')),
                ('name', models.CharField(max_length=255, verbose_name='Направление')),
                ('is_active', models.BooleanField(default=True, verbose_name='Активно')),
            ],
            options={
                'verbose_name': 'направление',
                'verbose_name_plural': 'Направления',
            },
        ),
        migrations.CreateModel(
            name='Organization',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=255, verbose_name='Организация')),
                ('is_active', models.BooleanField(default=True, verbose_name='Активна')),
                ('external_id', models.CharField(blank=True, max_length=255, null=True, unique=True, verbose_name='Идентификатор 1С')),
            ],
            options={
                'verbose_name': 'организация',
                'verbose_name_plural': 'Организации',
            },
        ),
        migrations.CreateModel(
            name='Site',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('name', models.CharField(max_length=255, verbose_name='Участок')),
                ('is_active', models.BooleanField(default=True, verbose_name='Активен')),
            ],
            options={
                'verbose_name': 'участок',
                'verbose_name_plural': 'Участки',
            },
        ),
        migrations.CreateModel(
            name='OperationKind',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('code', models.CharField(max_length=64, unique=True, verbose_name='Код')),
                ('name', models.CharField(max_length=255, verbose_name='Вид операции')),
                ('is_active', models.BooleanField(default=True, verbose_name='Активен')),
            ],
            options={
                'verbose_name': 'вид операции',
                'verbose_name_plural': 'Виды операций',
            },
        ),
        migrations.CreateModel(
            name='DocumentKind',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('code', models.CharField(max_length=64, unique=True, verbose_name='Код')),
                ('name', models.CharField(max_length=255, verbose_name='Вид документа')),
                ('is_active', models.BooleanField(default=True, verbose_name='Активен')),
            ],
            options={
                'verbose_name': 'вид документа',
                'verbose_name_plural': 'Виды документов',
            },
        ),
        migrations.CreateModel(
            name="WorkwearItem",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("code", models.CharField("Код", max_length=64, unique=True)),
                ("name", models.CharField("Наименование", max_length=255)),
                ("interval_days", models.PositiveIntegerField("Контрольный интервал, дней")),
                ("is_active", models.BooleanField("Активна", default=True)),
            ],
            options={
                "verbose_name": "позиция СИЗ",
                "verbose_name_plural": "Позиции СИЗ",
                "ordering": ["name", "pk"],
                "constraints": [models.CheckConstraint(condition=models.Q(interval_days__gt=0), name="workwear_interval_positive")],
            },
        ),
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
                ("organization", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="catalogs.organization", verbose_name="Организация")),
                ("last_seen_import", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="catalogs.personnelimport", verbose_name="Последняя выгрузка")),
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
