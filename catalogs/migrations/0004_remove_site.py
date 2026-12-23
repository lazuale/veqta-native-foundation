from django.db import migrations


def remove_site_metadata(apps, schema_editor):
    apps.get_model("contenttypes", "ContentType").objects.filter(
        app_label="catalogs", model="site"
    ).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("catalogs", "0003_department_context"),
        ("activity", "0002_departments"),
        ("documents", "0002_departments"),
    ]
    operations = [
        migrations.DeleteModel(name="Site"),
        migrations.RunPython(remove_site_metadata),
    ]
