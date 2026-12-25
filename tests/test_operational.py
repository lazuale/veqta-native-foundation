"""Проверка диапазона поиска и read-only сверки оригиналов."""

from datetime import date
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from activity.models import Work
from catalogs.models import Direction, DocumentKind, OperationKind
from documents.models import Document

from .test_workflows import actor, route


class OperationalChecks(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = actor("operational", "view_work", "view_document")
        cls.direction = Direction.objects.create(code="ops", name="Проверка")
        cls.kind = DocumentKind.objects.create(code="ops", name="СЗ")
        operation = OperationKind.objects.create(
            direction=cls.direction, code="ops", name="Запрос"
        )
        period = {
            "period_start": date(2026, 12, 1),
            "period_end": date(2026, 12, 31),
        }
        Work.objects.create(
            direction=cls.direction,
            operation_kind=operation,
            creator=cls.user,
            **period,
        )
        cls.doc = Document.objects.create(
            direction=cls.direction,
            operation_kind=operation,
            document_kind=cls.kind,
            registrar=cls.user,
            file="originals/probe",
            original_name="probe.txt",
            size_bytes=4,
            sha256=sha256(b"test").hexdigest(),
            **period,
        )

    def test_invalid_and_valid_range_in_both_registries(self):
        self.client.force_login(self.user)
        ranges = [
            ("2026-12-20", "2026-12-10", 0, False),
            ("2026-12-10", "2026-12-20", 1, True),
            ("2026-12-10", "2026-12-10", 1, True),
            ("2026-12-10", "", 1, True),
            ("", "2026-12-20", 1, True),
            ("", "", 1, True),
        ]
        for name in ("work_list", "document_list"):
            for start, end, count, valid in ranges:
                for fragment in (False, True):
                    with self.subTest(
                        name=name, start=start, end=end, fragment=fragment
                    ):
                        response = self.client.get(
                            route(name),
                            {"scope": "all", "period_start": start, "period_end": end},
                            headers={"HX-Request": "true"} if fragment else {},
                        )
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(response.context["form"].is_valid(), valid)
                        self.assertEqual(
                            response.context["page"].paginator.count, count
                        )
                        if not valid:
                            self.assertContains(response, "Окончание периода не может")

    def test_archive_check_is_read_only(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / self.doc.file.name
            path.parent.mkdir()
            path.write_bytes(b"test")
            with self.settings(MEDIA_ROOT=root):
                output, errors = StringIO(), StringIO()
                call_command("check_originals", stdout=output, stderr=errors)
                self.assertIn("замечаний: 0", output.getvalue())
                self.assertEqual(errors.getvalue(), "")
                path.write_bytes(b"fake")
                missing = Document.objects.create(
                    direction=self.direction,
                    operation_kind=self.doc.operation_kind,
                    document_kind=self.kind,
                    registrar=self.user,
                    file="originals/missing",
                    original_name="missing.txt",
                    size_bytes=1,
                    sha256="0" * 64,
                )
                orphan = root / "orphan"
                orphan.write_bytes(b"unused")
                link = root / "link"
                link.symlink_to(path)
                output, errors = StringIO(), StringIO()
                with self.assertRaises(CommandError):
                    call_command("check_originals", stdout=output, stderr=errors)
                for label in (
                    "Размер или SHA-256 не совпадает",
                    "Оригинал отсутствует",
                    "Без записи в БД",
                    "Недопустимый объект",
                ):
                    self.assertIn(label, errors.getvalue())
                self.assertEqual(path.read_bytes(), b"fake")
                self.assertEqual(orphan.read_bytes(), b"unused")
                self.assertTrue(link.is_symlink())
                self.assertTrue(Document.objects.filter(pk=missing.pk).exists())
                self.doc.refresh_from_db()
                self.assertEqual(self.doc.sha256, sha256(b"test").hexdigest())

    def test_archive_read_error_is_reported(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / self.doc.file.name
            path.parent.mkdir()
            path.write_bytes(b"test")
            errors = StringIO()
            with (
                self.settings(MEDIA_ROOT=root),
                patch.object(Path, "open", side_effect=PermissionError("synthetic")),
                self.assertRaises(CommandError),
            ):
                call_command("check_originals", stderr=errors)
            self.assertIn("Ошибка чтения", errors.getvalue())
            self.assertEqual(path.read_bytes(), b"test")

    def test_archive_walk_error_is_reported(self):
        def failed_walk(path, *, on_error):
            on_error(PermissionError("synthetic"))

        with (
            TemporaryDirectory() as directory,
            self.settings(MEDIA_ROOT=directory),
            patch.object(Path, "walk", failed_walk),
            self.assertRaisesMessage(CommandError, "Ошибка обхода архива"),
        ):
            call_command("check_originals")

    def test_archive_missing_root_fails(self):
        with (
            TemporaryDirectory() as directory,
            self.settings(MEDIA_ROOT=Path(directory) / "missing"),
            self.assertRaisesMessage(CommandError, "Корень"),
        ):
            call_command("check_originals")

    def test_search_distinguishes_direct_history_and_both_document_paths(self):
        from activity.models import WorkDocument, WorkEntry, WorkKind

        op = Work.objects.first().operation_kind
        rows = [
            Work.objects.create(
                direction=self.direction,
                operation_kind=op,
                creator=self.user,
                description="unique-search-token" if i in (0, 4) else "",
            )
            for i in range(6)
        ]
        for i in (1, 4):
            WorkEntry.objects.create(
                work=rows[i],
                actor=self.user,
                kind=WorkKind.NOTE,
                text="unique-search-token",
            )
        self.doc.number = "unique-search-token"
        self.doc.save(update_fields=["number"])
        for i in (2, 4):
            # Два назначения не должны умножать число работ.
            for purpose in ("basis", "material"):
                WorkDocument.objects.create(
                    work=rows[i], document=self.doc, purpose=purpose
                )
        for i in (3, 4):
            entry = WorkEntry.objects.create(
                work=rows[i], actor=self.user, kind=WorkKind.NOTE
            )
            entry.documents.add(self.doc)
        for user, expected in (
            (
                self.user,
                {
                    rows[0].pk: (True, False, False),
                    rows[1].pk: (False, True, False),
                    rows[2].pk: (False, False, True),
                    rows[3].pk: (False, False, True),
                    rows[4].pk: (True, True, True),
                },
            ),
            (
                actor("search-work-only", "view_work"),
                {
                    rows[0].pk: (True, False, False),
                    rows[1].pk: (False, True, False),
                    rows[4].pk: (True, True, False),
                },
            ),
        ):
            self.client.force_login(user)
            result = self.client.get(
                route("work_list"), {"scope": "all", "q": "unique-search-token"}
            )
            page = result.context["page"]
            self.assertEqual(page.paginator.count, len(expected))
            self.assertEqual(
                {
                    row.pk: (
                        row.direct_match,
                        row.history_match,
                        getattr(row, "document_match", False),
                    )
                    for row in page.object_list
                },
                expected,
            )
