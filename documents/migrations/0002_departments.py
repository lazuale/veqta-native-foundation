from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("documents", "0001_initial"),
        ("catalogs", "0003_department_context"),
    ]
    operations = [
        migrations.AddField(
            model_name="document", name="departments",
            field=models.ManyToManyField(blank=True, to="catalogs.department", verbose_name="Подразделения"),
        ),
        migrations.RemoveField(model_name="document", name="sites"),
    ]
