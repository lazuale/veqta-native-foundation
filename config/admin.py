from django.contrib.admin import AdminSite
from django.contrib.admin.apps import AdminConfig
from django.urls import reverse


class VeqtaAdminSite(AdminSite):
    site_header = "Администрирование VEQTA"

    def get_app_list(self, request, app_label=None):
        apps = super().get_app_list(request, app_label)
        if app_label:
            return apps
        groups = (
            (
                "organization_catalogs",
                "Организационные справочники",
                (
                    "Employee",
                    "Organization",
                    "Department",
                    "Position",
                    "Equipment",
                ),
            ),
            (
                "subject_catalogs",
                "Предметные справочники",
                (
                    "Site",
                    "Direction",
                    "OperationKind",
                    "DocumentKind",
                    "WorkwearItem",
                ),
            ),
            ("sync", "Синхронизация", ("CatalogImport",)),
            ("access", "Управление доступом", ("User", "Group")),
        )
        models = {}
        for app in apps:
            for model in app["models"]:
                models[model["object_name"]] = model
        result = []
        for label, title, names in groups:
            entries = [models.pop(name) for name in names if name in models]
            if entries:
                result.append(
                    {
                        "name": title,
                        "app_label": label,
                        "app_url": reverse("admin:index"),
                        "has_module_perms": True,
                        "models": entries,
                    }
                )
        for app in apps:
            remaining = [m for m in app["models"] if m["object_name"] in models]
            if remaining:
                result.append({**app, "models": remaining})
        return result


class VeqtaAdminConfig(AdminConfig):
    default_site = "config.admin.VeqtaAdminSite"
