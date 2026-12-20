"""Проверка единственного владельца моделей и штатных URL."""

from django.apps import apps
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import resolve, reverse


class ArchitectureTests(TestCase):
    def test_model_ownership(self):
        expected = {
            "accounts": {"User"},
            "catalogs": {"Direction", "Organization", "Site"},
            "documents": {"Document", "DocumentKind", "DocumentEntry"},
            "activity": {
                "OperationKind",
                "Work",
                "Request",
                "WorkDocument",
                "WorkEntry",
            },
            "personnel": {"Employee", "PersonnelImport"},
            "workwear": {"WorkwearItem", "WorkwearRequest", "WorkwearLine"},
        }
        for label, names in expected.items():
            self.assertEqual(
                {m.__name__ for m in apps.get_app_config(label).get_models()}, names
            )
        for model, owner in (
            ("document", "documents"),
            ("organization", "catalogs"),
            ("work", "activity"),
        ):
            self.assertEqual(
                list(
                    Permission.objects.filter(codename=f"view_{model}").values_list(
                        "content_type__app_label", flat=True
                    )
                ),
                [owner],
            )

    def test_project_composes_urls(self):
        for name, args, path in (
            ("home", [], "/"),
            ("activity:work_list", [], "/works/"),
            ("documents:document_list", [], "/documents/"),
            ("documents:document_detail", [1], "/documents/1/"),
            ("workwear:registry", [], "/workwear/"),
        ):
            self.assertEqual(reverse(name, args=args), path)
            self.assertEqual(resolve(path).view_name, name)
