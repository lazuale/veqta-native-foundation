import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("documents", "0002_departments"), ("catalogs", "0007_seed_pilot_classification")]
    operations = [
        migrations.AddField(
            model_name="document", name="operation_kind",
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, to="catalogs.operationkind", verbose_name="Вид операции"),
        ),
        migrations.AddField(
            model_name="document", name="context_origin",
            field=models.CharField(choices=[("standalone", "Самостоятельный"), ("inherited", "Из работы")], default="standalone", editable=False, max_length=12),
        ),
        migrations.AddConstraint(
            model_name="document",
            constraint=models.CheckConstraint(condition=models.Q(context_origin__in=["standalone", "inherited"]), name="document_context_origin_choice"),
        ),
    ]
