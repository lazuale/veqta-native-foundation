from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("activity", "0001_initial")]
    operations = [
        migrations.AddField(
            model_name="organization",
            name="external_id",
            field=models.CharField(
                "Идентификатор 1С", max_length=255, unique=True, null=True, blank=True
            ),
        ),
    ]
