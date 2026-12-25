"""Проверка единственного владельца моделей и штатных URL."""

from django.apps import apps
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import resolve, reverse


class ArchitectureTests(TestCase):
    def test_model_ownership(self):
        expected = {
            "accounts": {"User"},
            "catalogs": {
                "Direction",
                "Organization",
                "OperationKind",
                "DocumentKind",
                "WorkwearItem",
                "CatalogImport",
                "Department",
                "Position",
                "Equipment",
                "Employee",
            },
            "documents": {
                "Document",
                "DocumentEntry",
                "DocumentSubject",
                "DocumentEmployee",
                "DocumentEquipment",
                "DocumentEmployeeSubject",
                "DocumentEquipmentSubject",
            },
            "activity": {
                "Work",
                "Request",
                "WorkDocument",
                "WorkEntry",
                "WorkSubject",
                "WorkEmployee",
                "WorkEquipment",
                "WorkEmployeeSubject",
                "WorkEquipmentSubject",
            },
            "workwear": {"WorkwearRequest", "WorkwearLine"},
        }
        self.assertEqual(
            {
                app.label
                for app in apps.get_app_configs()
                if not app.name.startswith("django.")
            },
            set(expected),
        )
        for label, names in expected.items():
            self.assertEqual(
                {m.__name__ for m in apps.get_app_config(label).get_models()}, names
            )
        for model, owner in (
            ("document", "documents"),
            ("organization", "catalogs"),
            ("employee", "catalogs"),
            ("workwearitem", "catalogs"),
            ("operationkind", "catalogs"),
            ("documentkind", "catalogs"),
            ("catalogimport", "catalogs"),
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

    def test_archive_operation_owners(self):
        for name, args, owner in (
            ("documents:document_create", [], "documents.views"),
            ("documents:document_revision", [1], "documents.views"),
            ("documents:document_edit", [1], "documents.views"),
            ("activity:attachment_upload", [1, "basis"], "activity.document_views"),
        ):
            self.assertEqual(resolve(reverse(name, args=args)).func.__module__, owner)

    def test_work_and_request_operation_owners(self):
        for name, args, owner in (
            ("activity:work_create", [], "activity.work_views"),
            ("activity:work_complete", [1], "activity.work_views"),
            ("activity:request_create", [1], "activity.request_views"),
            ("activity:request_answer", [1, 2], "activity.request_views"),
            ("activity:request_contact", [1, 2], "activity.request_views"),
            ("activity:request_control", [1, 2], "activity.request_views"),
            ("activity:request_cancel", [1, 2], "activity.request_views"),
            ("activity:request_correct", [1, 2], "activity.request_views"),
        ):
            self.assertEqual(resolve(reverse(name, args=args)).func.__module__, owner)
