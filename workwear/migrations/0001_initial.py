from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    initial = True
    dependencies = [
        ("activity", "0002_organization_external_id"),
        ("personnel", "0001_initial"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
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
            name="WorkwearRequest",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField("Создана", auto_now_add=True)),
                ("request_date", models.DateField("Дата заявки", null=True, blank=True)),
                ("registered_at", models.DateTimeField("Время регистрации", null=True, blank=True)),
                ("organization", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="activity.organization", verbose_name="Организация")),
                ("created_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL, related_name="created_workwear_requests", verbose_name="Автор")),
                ("registered_by", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL, related_name="registered_workwear_requests", verbose_name="Регистратор", null=True, blank=True)),
            ],
            options={
                "verbose_name": "заявка на СИЗ",
                "verbose_name_plural": "Заявки на СИЗ",
                "ordering": ["-created_at", "-pk"],
                "constraints": [models.CheckConstraint(
                    condition=models.Q(registered_at__isnull=True, registered_by__isnull=True, request_date__isnull=True)
                    | models.Q(registered_at__isnull=False, registered_by__isnull=False, request_date__isnull=False),
                    name="workwear_registration_complete",
                )],
            },
        ),
        migrations.CreateModel(
            name="WorkwearLine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("request", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to="workwear.workwearrequest", related_name="lines", verbose_name="Заявка")),
                ("employee", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="personnel.employee", verbose_name="Сотрудник")),
                ("item", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to="workwear.workwearitem", verbose_name="Позиция СИЗ")),
            ],
            options={
                "verbose_name": "строка заявки",
                "verbose_name_plural": "Строки заявок",
                "constraints": [models.UniqueConstraint(fields=("request", "employee", "item"), name="workwear_unique_line")],
            },
        ),
    ]
