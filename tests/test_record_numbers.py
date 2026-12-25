"""Номера VEQTA, точный поиск, внешние номера и права доступа."""

from django.test import SimpleTestCase, TestCase

from activity.models import Purpose, Work, WorkDocument, WorkEntry, WorkKind
from activity.queries import work_search
from catalogs.models import Direction, DocumentKind, OperationKind, Organization
from documents.models import Document
from documents.queries import document_match, document_match_ids
from shared.record_numbers import parse_record_number
from workwear.models import WorkwearRequest
from workwear.queries import registry_queryset

from .test_workflows import actor, route


class RecordNumberParserTests(SimpleTestCase):
    def test_number_forms_and_bounds(self):
        for term, expected in (
            ("125", (None, 125)),
            (" № 00125 ", ("", 125)),
            ("РАБОТА №125", ("работа", 125)),
            ("Документ № 125", ("документ", 125)),
            ("Заявка № 125", ("заявка", 125)),
            ("9223372036854775807", (None, 2**63 - 1)),
            ("№9223372036854775808", ("", 0)),
            ("№" + "9" * 200, ("", 0)),
            ("0", (None, 0)),
            ("СЗ-125", None),
            ("١٢٥", None),
            ("", None),
        ):
            with self.subTest(term=term):
                self.assertEqual(parse_record_number(term), expected)


class RecordNumberTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = actor("number-reader", "view_work", "view_document", "change_work")
        cls.restricted = actor("number-restricted", "view_work")
        direction = Direction.objects.create(code="record", name="Направление")
        operation = OperationKind.objects.create(
            direction=direction, code="record", name="Операция"
        )
        kind = DocumentKind.objects.create(code="record", name="СЗ")
        cls.work = Work.objects.create(
            direction=direction,
            operation_kind=operation,
            creator=cls.user,
            assignee=cls.user,
        )
        cls.other = Work.objects.create(
            direction=direction,
            operation_kind=operation,
            creator=cls.user,
            assignee=cls.restricted,
            description=f"№ {cls.work.pk}",
        )
        cls.doc = Document.objects.create(
            direction=direction,
            operation_kind=operation,
            document_kind=kind,
            registrar=cls.user,
            number="Внешний-123",
            original_name="original.pdf",
            file="originals/number-1",
            sha256="0" * 64,
            size_bytes=1,
        )
        cls.revision = Document.objects.create(
            direction=direction,
            operation_kind=operation,
            document_kind=kind,
            registrar=cls.user,
            number=f"№ {cls.doc.pk}",
            original_name="revision.pdf",
            file="originals/number-2",
            sha256="0" * 64,
            size_bytes=1,
            supersedes=cls.doc,
        )
        for purpose in (Purpose.BASIS, Purpose.MATERIAL):
            WorkDocument.objects.create(
                work=cls.other, document=cls.doc, purpose=purpose
            )
        entry = WorkEntry.objects.create(
            work=cls.work, actor=cls.user, kind=WorkKind.NOTE
        )
        entry.documents.add(cls.doc)
        org = Organization.objects.create(name="Организация")
        cls.ppe = WorkwearRequest.objects.create(organization=org, created_by=cls.user)
        WorkwearRequest.objects.create(organization=org, created_by=cls.user)

    def test_explicit_work_number_and_document_permissions(self):
        rows = Work.objects.all()
        for q in (f"№ {self.work.pk}", self.work.record_label):
            self.assertEqual(list(work_search(rows, q, True)), [self.work])
        self.assertIn(self.work, work_search(rows, str(self.work.pk), False))
        self.assertFalse(work_search(rows, "№" + "9" * 100, True).exists())
        self.assertFalse(work_search(rows, "Заявка № 1", True).exists())
        linked = work_search(rows, self.doc.record_label, True)
        self.assertCountEqual(list(linked), [self.work, self.other])
        self.assertFalse(work_search(rows, self.doc.record_label, False).exists())
        self.client.force_login(self.restricted)
        response = self.client.get(
            route("work_list"), {"scope": "all", "q": self.doc.record_label}
        )
        self.assertEqual(list(response.context["page"]), [])
        response = self.client.get(
            route("work_list"), {"scope": "all", "q": self.work.record_label}
        )
        self.assertEqual(list(response.context["page"]), [self.work])

    def test_document_exact_number_distinct_from_external_number(self):
        for query in (f"№{self.doc.pk}", self.doc.record_label):
            self.assertEqual(
                list(Document.objects.filter(document_match(query))), [self.doc]
            )
            self.assertEqual(list(document_match_ids(query)), [{"pk": self.doc.pk}])
        self.assertIn(
            self.doc, Document.objects.filter(document_match(str(self.doc.pk)))
        )
        self.assertFalse(Document.objects.filter(document_match("Работа № 1")).exists())
        self.assertEqual(
            list(Document.objects.filter(document_match("Внешний-123"))), [self.doc]
        )
        self.assertNotEqual(self.doc.record_label, self.revision.record_label)
        self.assertEqual(str(self.doc), self.doc.numbered_name)
        self.assertEqual(str(self.work), self.work.numbered_name)

    def test_labels_registry_card_picker_and_filter_intersection(self):
        self.client.force_login(self.user)
        for name, params, label in (
            (
                "work_list",
                {"scope": "all", "q": self.work.record_label},
                self.work.record_label,
            ),
            ("document_list", {"q": self.doc.record_label}, self.doc.record_label),
        ):
            response = self.client.get(route(name), params)
            self.assertContains(response, label)
            self.assertEqual(len(response.context["page"]), 1)
        self.assertContains(
            self.client.get(route("work_detail", self.work.pk)), self.work.record_label
        )
        self.assertContains(
            self.client.get(route("document_detail", self.doc.pk)),
            self.doc.record_label,
        )
        response = self.client.get(
            route("document_list"),
            {"q": self.doc.record_label, "number": "не совпадает"},
        )
        self.assertEqual(list(response.context["page"]), [])
        response = self.client.get(
            route("attachment_create", self.work.pk, "basis"),
            {"document_q": self.doc.record_label},
        )
        self.assertContains(response, self.doc.numbered_name)
        field = response.context["form"].fields["document"]
        self.assertEqual(field.document_picker["page"].paginator.count, 1)

    def test_workwear_query_number_and_bounds(self):
        for query in (
            f"№ {self.ppe.pk}",
            f"Заявка № {self.ppe.pk}",
            str(self.ppe.pk),
        ):
            self.assertEqual(
                list(
                    registry_queryset({"organization": None, "status": "", "q": query})
                ),
                [self.ppe],
            )
        for query in ("Документ № 1", "№" + "9" * 200):
            self.assertFalse(
                registry_queryset(
                    {"organization": None, "status": "", "q": query}
                ).exists()
            )
