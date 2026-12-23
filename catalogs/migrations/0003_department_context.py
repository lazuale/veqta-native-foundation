from django.conf import settings
from django.db import migrations


def guard_site(apps, schema_editor):
    """Не переносить историю старого справочника по совпадению названий или PK."""
    for label, model in (
        ("catalogs", "Site"),
    ):
        if apps.get_model(label, model).objects.exists():
            raise RuntimeError("Legacy Site records require a separately approved mapping.")
    for label, model in (("activity", "WorkEntry"), ("documents", "DocumentEntry")):
        if apps.get_model(label, model).objects.filter(changes__has_key="sites").exists():
            raise RuntimeError("Legacy Site history requires a separately approved mapping.")
    ct = apps.get_model("contenttypes", "ContentType").objects.filter(
        app_label="catalogs", model="site"
    ).first()
    if ct:
        if apps.get_model("admin", "LogEntry").objects.filter(content_type=ct).exists():
            raise RuntimeError("Legacy Site admin history must be preserved.")
        if (
            apps.get_model("auth", "Group").objects.filter(
                permissions__content_type=ct
            ).exists()
            or apps.get_model(*settings.AUTH_USER_MODEL.split(".")).objects.filter(
                user_permissions__content_type=ct
            ).exists()
        ):
            raise RuntimeError("Legacy Site permission assignments require review.")


class Migration(migrations.Migration):
    dependencies = [
        ("catalogs", "0002_catalog_foundation"),
        ("activity", "0001_initial"),
        ("documents", "0001_initial"),
        ("admin", "0003_logentry_add_action_flag_choices"),
    ]
    operations = [
        migrations.RunPython(guard_site),
        migrations.RemoveField(model_name="department", name="organizations"),
    ]
