"""Регрессионные проверки упрощений ORM в изолированном контуре."""

from django import forms
from django.test import TestCase

from activity.forms import AttachmentForm
from activity.models import Work
from activity.queries import work_search
from catalogs.models import (
    Department,
    Direction,
    DocumentKind,
    OperationKind,
    Organization,
)
from documents.models import Document
from documents.queries import document_choice_labels, documents_for_choice

from .test_workflows import actor


class ORMProjectionTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = actor("cr016-contract", "view_work", "change_work", "view_document")
        cls.direction = Direction.objects.create(name="Табель %_")
        cls.operation = OperationKind.objects.create(
            direction=cls.direction, name="Сверка"
        )
        kind = DocumentKind.objects.create(name="Записка")
        org = Organization.objects.create(name="Организация")
        dep = Department.objects.create(name="Подразделение")
        cls.doc = Document.objects.create(
            direction=cls.direction,
            operation_kind=cls.operation,
            document_kind=kind,
            registrar=cls.user,
            number="17",
            original_name="test.pdf",
            file="synthetic/cr016",
            sha256="0" * 64,
            size_bytes=1,
        )
        cls.doc.organizations.add(org)
        cls.doc.departments.add(dep)

    def test_choice_validation_does_not_load_label_relations(self):
        with self.assertNumQueries(1):
            form = AttachmentForm({"document": self.doc.pk})
            self.assertTrue(form.is_valid(), form.errors)
            self.assertEqual(form.cleaned_data["document"].pk, self.doc.pk)
        field = forms.ModelMultipleChoiceField(queryset=documents_for_choice())
        with self.assertNumQueries(1):
            self.assertEqual([x.pk for x in field.clean([self.doc.pk])], [self.doc.pk])
        expected = str(self.doc)
        with self.assertNumQueries(3):
            labels = [str(d) for d in document_choice_labels(documents_for_choice())]
        self.assertIn(expected, labels)
        self.assertIn("Организация", expected)
        self.assertIn("Подразделение", expected)
        self.assertFalse(AttachmentForm({"document": 0}).is_valid())

    def test_heading_contains_both_names_and_handles_null_operation(self):
        normal = Work.objects.create(
            creator=self.user, direction=self.direction, operation_kind=self.operation
        )
        direct = Work.objects.create(creator=self.user, direction=self.direction)
        for term, expected in (
            ("табель", {normal.pk, direct.pk}),
            ("%_", {normal.pk, direct.pk}),
            ("сверка", {normal.pk}),
            ("сверка табель", {normal.pk}),
            ("несуществующее", set()),
        ):
            with self.subTest(term=term):
                result = list(work_search(Work.objects.all(), term, False))
                self.assertEqual({w.pk for w in result}, expected)
                self.assertTrue(all(w.direct_match for w in result))
