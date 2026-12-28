from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase

from django import forms
from django.contrib import messages
from django.contrib.messages.storage.base import Message
from django.core.files.base import ContentFile
from django.template.loader import render_to_string

from activity.naming import work_name
from shared.presentation import work_count_label
from shared.staticfiles import VersionedStaticFilesStorage


class PresentationTests(TestCase):
    def test_work_count(self):
        for count, label in (
            (0, "0 работ"),
            (1, "1 работа"),
            (2, "2 работы"),
            (5, "5 работ"),
            (11, "11 работ"),
            (21, "21 работа"),
            (114, "114 работ"),
            (122, "122 работы"),
        ):
            with self.subTest(count=count):
                self.assertEqual(work_count_label(count), label)

    def test_registry_name_does_not_duplicate_period(self):
        args = (
            SimpleNamespace(name="Сверка"),
            SimpleNamespace(name="ГСМ"),
            [SimpleNamespace(name="АВМ")],
            [SimpleNamespace(name="Хорино")],
            date(2026, 12, 1),
            date(2026, 12, 31),
        )
        self.assertEqual(work_name(*args), "Сверка ГСМ — АВМ — Хорино — 12.2026")
        self.assertEqual(work_name(*args, registry=True), "Сверка · ГСМ — АВМ — Хорино")

    def test_registry_name_omits_repeated_direction(self):
        direction = SimpleNamespace(name="Табельный учёт")
        operation = SimpleNamespace(name="Табельный учёт и проверка")
        self.assertEqual(
            work_name(operation, direction, [], [], None, None),
            operation.name,
        )

    def test_self_describing_pilot_leaf_omits_parent(self):
        direction = SimpleNamespace(name="Табельный учёт")
        operation = SimpleNamespace(
            name="Допуски и отстранения", code="admission_suspension"
        )
        self.assertEqual(
            work_name(operation, direction, [], [], None, None), operation.name
        )

    def test_asset_identity_changes_between_releases(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "first").mkdir()
            (root / "second").mkdir()
            (root / "first" / "ui.css").write_bytes(b"first")
            (root / "second" / "ui.css").write_bytes(b"second")
            first = VersionedStaticFilesStorage(
                location=root / "first", base_url="/static/"
            )
            second = VersionedStaticFilesStorage(
                location=root / "second", base_url="/static/"
            )
            self.assertRegex(
                first.url("ui.css"), r"^/static/ui[.]css[?]v=[0-9a-f]{16}$"
            )
            self.assertEqual(first.url("ui.css"), first.url("ui.css"))
            self.assertNotEqual(first.url("ui.css"), second.url("ui.css"))

    def test_public_static_permissions_are_independent_of_private_uploads(self):
        with TemporaryDirectory() as directory:
            storage = VersionedStaticFilesStorage(
                location=directory, base_url="/static/"
            )
            name = storage.save("veqta/ui.css", ContentFile(b"public"))
            asset = Path(storage.path(name))
            self.assertEqual(asset.stat().st_mode & 0o777, 0o644)
            self.assertEqual(asset.parent.stat().st_mode & 0o777, 0o755)


class VisualPatternsTests(TestCase):
    def test_work_status_palette_and_waiting_text(self):
        for status, waiting, detailed, label, tone, expected in (
            ("open", False, False, "Открыта", "primary", "Открыта"),
            ("open", True, False, "Открыта", "warning", "Ожидает ответ"),
            (
                "open",
                True,
                True,
                "Открыта",
                "warning",
                "Открыта · Ожидает ответ",
            ),
            ("completed", True, False, "Завершена", "success", "Завершена"),
            ("cancelled", False, False, "Отменена", "secondary", "Отменена"),
        ):
            with self.subTest(status=status, waiting=waiting, detailed=detailed):
                work = SimpleNamespace(status=status, get_status_display=label)
                html = render_to_string(
                    "activity/work_status.html",
                    {"work": work, "waiting": waiting, "detailed": detailed},
                )
                self.assertIn(f"text-{tone}-emphasis bg-{tone}-subtle", html)
                self.assertIn(f">{expected}</span>", html)

    def test_message_severity_is_independent_of_extra_tags(self):
        for level, tone, role in (
            (messages.DEBUG, "info", "status"),
            (messages.INFO, "info", "status"),
            (messages.SUCCESS, "success", "status"),
            (messages.WARNING, "warning", "alert"),
            (messages.ERROR, "danger", "alert"),
        ):
            with self.subTest(level=level):
                html = render_to_string(
                    "components/messages.html",
                    {"messages": [Message(level, "Проверка", extra_tags="ui")]},
                )
                self.assertIn(f"alert-{tone}", html)
                self.assertIn(f'role="{role}"', html)

    def test_field_help_and_errors_are_associated(self):
        class ExampleForm(forms.Form):
            value = forms.CharField(label="Значение", help_text="Подсказка")

        form = ExampleForm(data={"value": ""})
        self.assertFalse(form.is_valid())
        html = render_to_string("components/field.html", {"field": form["value"]})
        self.assertIn('for="id_value"', html)
        self.assertIn('id="id_value_helptext"', html)
        self.assertIn('id="id_value_error"', html)
        self.assertIn('aria-invalid="true"', html)
        self.assertIn('aria-describedby="id_value_helptext id_value_error"', html)
