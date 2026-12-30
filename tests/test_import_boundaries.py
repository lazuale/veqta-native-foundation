"""Статические границы владельцев данных и зависимости без HTTP."""

import ast
from importlib.util import resolve_name
from pathlib import Path
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1]
DEPENDENCIES = {
    "accounts": {"shared"},
    "catalogs": {"shared"},
    "documents": {"catalogs", "shared"},
    "activity": {"catalogs", "documents", "shared"},
    "workwear": {"catalogs", "shared"},
    "shared": set(),
}
NON_HTTP_MODULES = (
    "activity/forms.py",
    "activity/history.py",
    "activity/history_display.py",
    "activity/queries.py",
    "activity/services.py",
    "activity/originals.py",
    "documents/forms.py",
    "documents/history.py",
    "documents/originals.py",
    "documents/queries.py",
    "shared/changes.py",
    "workwear/forms.py",
    "workwear/queries.py",
    "workwear/services.py",
    "workwear/selection.py",
)


def imported_modules(path):
    """Возвращает абсолютные и внутрипакетные импорты из исходника."""
    package = ".".join(path.relative_to(ROOT).parts[:-1])
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (name.name for name in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level:
                module = resolve_name("." * node.level + module, package)
            yield module
            # from documents import views тоже является зависимостью от documents.views.
            yield from (f"{module}.{name.name}" for name in node.names)


class ImportBoundaryTests(TestCase):
    def test_app_dependency_direction(self):
        for owner, allowed in DEPENDENCIES.items():
            for path in (ROOT / owner).rglob("*.py"):
                if "migrations" in path.parts:
                    continue
                for imported in imported_modules(path):
                    dependency = imported.split(".")[0]
                    if dependency in DEPENDENCIES or dependency == "config":
                        with self.subTest(
                            path=path.relative_to(ROOT), imported=imported
                        ):
                            self.assertIn(dependency, allowed | {owner})
                            if dependency != owner:
                                self.assertFalse(
                                    set(imported.split(".")[1:])
                                    & {
                                        "views",
                                        "work_views",
                                        "request_views",
                                        "document_views",
                                        "view_helpers",
                                    }
                                )

    def test_non_http_modules_do_not_import_http(self):
        forbidden = (
            "django.http",
            "django.shortcuts",
            "django.views",
            "django.contrib.messages",
            "shared.http",
            "activity.view_helpers",
            "activity.views",
            "activity.work_views",
            "activity.request_views",
            "activity.document_views",
            "documents.views",
            "workwear.views",
        )
        for file in NON_HTTP_MODULES:
            for imported in imported_modules(ROOT / file):
                with self.subTest(file=file, imported=imported):
                    self.assertFalse(
                        any(
                            imported == name or imported.startswith(name + ".")
                            for name in forbidden
                        )
                    )

    def test_query_modules_do_not_call_write_methods(self):
        methods = {
            "create",
            "update",
            "delete",
            "save",
            "bulk_create",
            "bulk_update",
            "get_or_create",
            "update_or_create",
        }
        for module in (
            "activity/queries.py",
            "catalogs/card_queries.py",
            "documents/queries.py",
            "workwear/queries.py",
        ):
            path = ROOT / module
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                    with self.subTest(module=module, line=node.lineno):
                        self.assertNotIn(node.func.attr, methods)

    def test_workwear_selection_does_not_depend_on_write_services(self):
        for name in ("forms.py", "selection.py", "queries.py"):
            for imported in imported_modules(ROOT / "workwear" / name):
                with self.subTest(file=name, imported=imported):
                    self.assertFalse(
                        imported == "workwear.services"
                        or imported.startswith("workwear.services.")
                    )
