from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("activity", "0001_initial"),
        ("catalogs", "0003_department_context"),
    ]
    operations = [
        migrations.AddField(
            model_name="work", name="departments",
            field=models.ManyToManyField(blank=True, to="catalogs.department", verbose_name="Подразделения"),
        ),
        migrations.RemoveField(model_name="work", name="sites"),
    ]
