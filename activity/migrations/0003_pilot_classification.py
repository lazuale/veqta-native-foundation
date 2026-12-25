import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("activity", "0002_departments"), ("catalogs", "0007_seed_pilot_classification"), ("documents", "0003_pilot_classification")]
    operations = [
        migrations.AlterField(
            model_name="work", name="operation_kind",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="catalogs.operationkind", verbose_name="Вид операции"),
        ),
    ]
