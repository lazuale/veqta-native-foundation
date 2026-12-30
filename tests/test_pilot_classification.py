"""P1: все пары категорий, начальные данные, наследование в архиве и отсутствие двойного подсчёта."""

import json
from importlib import import_module
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from django.apps import apps
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext

from activity.forms import WorkFilter, WorkForm
from activity.models import Work, WorkDocument, WorkEntry, WorkKind
from activity.queries import work_search
from catalogs.card_criteria import ACTIONS, SUBJECTS
from catalogs.models import Direction, DocumentKind, OperationKind
from documents.forms import DocumentFilter, DocumentForm
from documents.models import ContextOrigin, Document
from documents.queries import archive_queryset

from .test_workflows import REGULAR, actor, route


class PilotClassificationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = actor("p1-pilot", *REGULAR)
        cls.kind = DocumentKind.objects.get(code="memo")

    def setUp(self):
        files = TemporaryDirectory()
        self.addCleanup(files.cleanup)
        setting = override_settings(MEDIA_ROOT=files.name)
        setting.enable()
        self.addCleanup(setting.disable)

    def test_seed_and_guard(self):
        self.assertEqual(Direction.objects.count(), 7)
        self.assertEqual(OperationKind.objects.count(), 9)
        self.assertEqual(DocumentKind.objects.count(), 11)
        self.assertEqual(Direction.objects.filter(allows_direct=True).count(), 3)
        seed = import_module("catalogs.migrations.0007_seed_pilot_classification").seed
        guard = import_module(
            "catalogs.migrations.0006_pilot_classification"
        ).require_empty_pilot
        editor = SimpleNamespace(connection=connection)
        before = list(Direction.objects.values_list("pk", "code"))
        seed(apps, editor)
        self.assertEqual(before, list(Direction.objects.values_list("pk", "code")))
        with self.assertRaisesRegex(RuntimeError, "requires empty"):
            guard(apps, editor)
        Direction.objects.filter(code="incidents").update(name="Conflict")
        with self.assertRaisesRegex(RuntimeError, "conflict"):
            seed(apps, editor)
        self.assertEqual(Direction.objects.get(code="incidents").name, "Conflict")
        Direction.objects.create(
            code="unexpected", name="Unexpected", allows_direct=True
        )
        with self.assertRaisesRegex(RuntimeError, "unexpected"):
            seed(apps, editor)

    def test_every_pair_in_both_forms(self):
        roots = list(Direction.objects.all())
        children = [None, *OperationKind.objects.all()]
        valid = 0
        for root in roots:
            for child in children:
                expected = (root.allows_direct and child is None) or (
                    not root.allows_direct
                    and child is not None
                    and child.direction_id == root.pk
                )
                payload = {
                    "direction": root.pk,
                    "operation_kind": child.pk if child else "",
                }
                with self.subTest(root=root.code, child=child.code if child else None):
                    leaf = child.code if child else root.code
                    subjects = SUBJECTS.get(leaf, ())
                    actions = ACTIONS.get(leaf, ())
                    form = WorkForm(
                        data={
                            **payload,
                            "priority": "normal",
                            "card_subjects": [subjects[0][0]] if subjects else [],
                            "card_action": actions[0] if actions else "",
                            "due_date": "2026-12-26",
                            "description": "Synthetic P2 classification",
                        },
                        user=self.user,
                    )
                    self.assertEqual(form.is_valid(), expected, form.errors)
                    doc = DocumentForm(
                        data={**payload, "document_kind": self.kind.pk},
                        files={"file": SimpleUploadedFile("p1.txt", b"synthetic")},
                    )
                    self.assertEqual(doc.is_valid(), expected, doc.errors)
                    valid += expected
        self.assertEqual(valid, 12)
        self.assertEqual(len(roots) * len(children), 70)

    def test_inactive_and_unknown_category(self):
        root = Direction.objects.get(code="pl_fuel")
        operation = OperationKind.objects.get(code="routes_norms")
        payload = {
            "direction": root.pk,
            "operation_kind": operation.pk,
            "priority": "normal",
        }
        OperationKind.objects.filter(pk=operation.pk).update(is_active=False)
        self.assertFalse(WorkForm(data=payload, user=self.user).is_valid())
        self.assertFalse(
            WorkForm(
                data={**payload, "operation_kind": 999999}, user=self.user
            ).is_valid()
        )
        Direction.objects.filter(pk=root.pk).update(is_active=False)
        self.assertFalse(WorkForm(data=payload, user=self.user).is_valid())

    def test_classification_filter_choices_share_parent_metadata_reads(self):
        direction = Direction.objects.get(code="pl_fuel")
        operation = OperationKind.objects.get(code="routes_norms")
        for form_type in (WorkFilter, DocumentFilter):
            with self.subTest(form=form_type.__name__):
                with CaptureQueriesContext(connection) as queries:
                    form = form_type({}, user=self.user)
                    direction_html = str(form["direction"])
                    operation_html = str(form["operation_kind"])
                for model in (Direction, OperationKind):
                    table = model._meta.db_table
                    reads = [q for q in queries if f'FROM "{table}"' in q["sql"]]
                    self.assertEqual(len(reads), 1, reads)
                self.assertIn(direction.name, direction_html)
                self.assertIn(operation.name, operation_html)
                self.assertEqual(
                    json.loads(
                        form.fields["operation_kind"].widget.attrs[
                            "data-classification-parents"
                        ]
                    )[str(operation.pk)],
                    direction.pk,
                )
                bound = form_type(
                    {"direction": direction.pk, "operation_kind": operation.pk},
                    user=self.user,
                )
                self.assertTrue(bound.is_valid(), bound.errors)
                self.assertEqual(bound.cleaned_data["operation_kind"], operation)
                invalid = form_type(
                    {"direction": direction.pk, "operation_kind": 999999},
                    user=self.user,
                )
                self.assertFalse(invalid.is_valid())

    def test_direct_and_inherited_document_context(self):
        self.client.force_login(self.user)
        root = Direction.objects.get(code="incidents")
        other = Direction.objects.get(code="pl_fuel")
        child = OperationKind.objects.get(code="routes_norms")
        response = self.client.post(
            route("work_create"),
            {
                "direction": root.pk,
                "priority": "normal",
                "assignee": self.user.pk,
                "new_basis-file": SimpleUploadedFile("basis.txt", b"one"),
                "new_basis-document_kind": self.kind.pk,
            },
        )
        self.assertEqual(response.status_code, 302)
        work = Work.objects.get()
        doc = Document.objects.get()
        self.assertIsNone(work.operation_kind_id)
        self.assertEqual(work.display_name, "Происшествия")
        self.assertEqual(doc.direction_id, root.pk)
        self.assertIsNone(doc.operation_kind_id)
        self.assertEqual(doc.context_origin, ContextOrigin.INHERITED)
        self.assertEqual(
            doc.entries.get().changes["context_origin"]["after"],
            ContextOrigin.INHERITED,
        )
        # Подставленная самостоятельная категория не должна переопределять контекст работы.
        response = self.client.post(
            route("attachment_upload", work.pk, "material"),
            {
                "direction": other.pk,
                "operation_kind": child.pk,
                "context_origin": "standalone",
                "document_kind": self.kind.pk,
                "file": SimpleUploadedFile("material.txt", b"two"),
            },
        )
        self.assertEqual(response.status_code, 302)
        attached = Document.objects.get(original_name="material.txt")
        self.assertEqual(
            (
                attached.direction_id,
                attached.operation_kind_id,
                attached.context_origin,
            ),
            (root.pk, None, ContextOrigin.INHERITED),
        )
        # Самостоятельно зарегистрированный документ сохраняет свой контекст после привязки.
        response = self.client.post(
            route("document_create"),
            {
                "direction": other.pk,
                "operation_kind": child.pk,
                "document_kind": self.kind.pk,
                "file": SimpleUploadedFile("standalone.txt", b"three"),
                "number": "forged",
                "context_origin": "inherited",
            },
        )
        self.assertEqual(response.status_code, 302)
        independent = Document.objects.get(original_name="standalone.txt")
        self.assertEqual(independent.context_origin, ContextOrigin.STANDALONE)
        self.assertEqual(independent.number, "")
        self.client.post(
            route("attachment_create", work.pk, "basis"), {"document": independent.pk}
        )
        independent.refresh_from_db()
        self.assertEqual(
            (independent.direction_id, independent.operation_kind_id),
            (other.pk, child.pk),
        )
        self.assertEqual(independent.context_origin, ContextOrigin.STANDALONE)
        WorkDocument.objects.create(work=work, document=independent, purpose="material")
        self.assertEqual(Document.objects.count(), 3)
        self.assertEqual(Work.objects.count(), 1)
        self.assertGreater(WorkEntry.objects.count(), 0)
        form = DocumentFilter({"direction": other.pk, "operation_kind": child.pk})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(list(archive_queryset(form.cleaned_data)), [independent])
        invalid = DocumentFilter({"direction": root.pk, "operation_kind": child.pk})
        self.assertFalse(invalid.is_valid())

    def test_search_operation_snapshot_through_two_independent_link_paths(self):
        root = Direction.objects.get(code="incidents")
        other = Direction.objects.get(code="pl_fuel")
        operation = OperationKind.objects.get(code="routes_norms")
        work = Work.objects.create(direction=root, creator=self.user)
        document = Document.objects.create(
            direction=other,
            operation_kind=operation,
            document_kind=self.kind,
            registrar=self.user,
            original_name="snapshot.txt",
            file="synthetic/snapshot.txt",
            sha256="0" * 64,
            size_bytes=1,
        )
        for purpose in ("basis", "material"):
            WorkDocument.objects.create(work=work, document=document, purpose=purpose)
        entry = WorkEntry.objects.create(work=work, actor=self.user, kind=WorkKind.NOTE)
        entry.documents.add(document)
        term = operation.name
        self.assertEqual(
            list(
                work_search(Work.objects.all(), term, True).values_list(
                    "pk", "direct_match", "history_match", "document_match"
                )
            ),
            [(work.pk, False, False, True)],
        )
        self.assertFalse(work_search(Work.objects.all(), term, False).exists())
