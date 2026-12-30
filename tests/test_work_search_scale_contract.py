"""Контракт поиска: совпадения, независимые связи и ограничения доступа."""

from django.test import TestCase

from activity.models import Purpose, Work, WorkDocument, WorkEntry, WorkKind
from catalogs.models import (
    Department,
    Direction,
    DocumentKind,
    OperationKind,
    Organization,
)
from documents.models import Document

from .test_workflows import actor, route


class WorkSearchScaleContractTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.full = actor("search-scale-full", "view_work", "view_document")
        cls.restricted = actor("search-scale-restricted", "view_work")
        cls.denied = actor("search-scale-denied", "view_document")
        direction = Direction.objects.create(code="scale-contract", name="Табель")
        operation = OperationKind.objects.create(
            direction=direction, code="scale-contract", name="Сверка"
        )
        kind = DocumentKind.objects.create(code="scale-contract", name="Служебка")
        cls.org = Organization.objects.create(name="Общий фильтр")
        matched_org = Organization.objects.create(name="МЕТКА%_ организация")
        cls.site = Department.objects.create(name="Общий участок")
        matched_site = Department.objects.create(name="метка%_ участок")
        doc_org = Organization.objects.create(name="метка%_ архив")

        def document(i, **fields):
            return Document.objects.create(
                direction=direction,
                operation_kind=operation,
                document_kind=kind,
                registrar=cls.full,
                original_name=f"test-{i}.pdf",
                file=f"originals/search-scale-{i}",
                sha256="0" * 64,
                size_bytes=1,
                **fields,
            )

        by_number = document(0, number="МЕТКА%_")
        by_org = document(1)
        by_org.organizations.add(doc_org)
        cls.expected = {}
        for i in range(32):
            row = Work.objects.create(
                direction=direction,
                operation_kind=operation,
                creator=cls.full,
                assignee=cls.full if i % 2 else cls.restricted,
                description="метка%_" if i % 8 in (0, 6) else "меткаZZ",
            )
            row.organizations.add(cls.org)
            row.departments.add(cls.site)
            source = i % 8
            if source == 1:
                row.organizations.add(matched_org)
            if source == 2:
                row.departments.add(matched_site)
            if source in (4, 6):
                for purpose in (Purpose.BASIS, Purpose.MATERIAL):
                    WorkDocument.objects.create(
                        work=row, document=by_number, purpose=purpose
                    )
            if source in (3, 5, 6):
                # Несколько записей истории не должны дублировать строку реестра.
                for _ in range(2):
                    entry = WorkEntry.objects.create(
                        work=row,
                        actor=cls.full,
                        kind=WorkKind.NOTE,
                        text="МЕТКА%_" if source in (3, 6) else "",
                    )
                    if source in (5, 6):
                        entry.documents.add(by_org)
            if source != 7:
                cls.expected[row.pk] = (
                    source in (0, 1, 2, 6),
                    source in (3, 6),
                    source in (4, 5, 6),
                )

    def test_literal_search_all_pages_order_flags_and_independent_filters(self):
        for user, document_access in ((self.full, True), (self.restricted, False)):
            self.client.force_login(user)
            expected = {
                pk: (direct, history, doc and document_access)
                for pk, (direct, history, doc) in self.expected.items()
                if direct or history or (doc and document_access)
            }
            for sort in ("recent", "old"):
                keys = sorted(expected, reverse=sort == "recent")
                received = []
                for page_no in range(1, 3) if len(keys) > 25 else (1,):
                    response = self.client.get(
                        route("work_list"),
                        {
                            "q": "метка%_",
                            "scope": "all",
                            "organization": self.org.pk,
                            "department": self.site.pk,
                            "sort": sort,
                            "page": page_no,
                        },
                        headers={"HX-Request": "true"} if page_no > 1 else {},
                    )
                    self.assertEqual(response.status_code, 200)
                    page = response.context["page"]
                    self.assertEqual(page.paginator.count, len(keys))
                    self.assertEqual(page.number, page_no)
                    for row in page:
                        self.assertEqual(
                            (
                                row.direct_match,
                                row.history_match,
                                getattr(row, "document_match", False),
                            ),
                            expected[row.pk],
                        )
                        received.append(row.pk)
                self.assertEqual(received, keys)

    def test_combined_heading_and_scope_and_empty_results(self):
        self.client.force_login(self.full)
        response = self.client.get(
            route("work_list"), {"scope": "mine", "q": "сверка табель", "sort": "old"}
        )
        page = response.context["page"]
        expected = list(
            Work.objects.filter(assignee=self.full)
            .order_by("pk")
            .values_list("pk", flat=True)
        )
        self.assertEqual(page.paginator.count, len(expected))
        self.assertEqual([row.pk for row in page], expected)
        self.assertTrue(all(row.direct_match for row in page))
        response = self.client.get(
            route("work_list"), {"scope": "all", "q": "несуществующее значение"}
        )
        self.assertEqual(response.context["page"].paginator.count, 0)
        self.client.force_login(self.denied)
        self.assertEqual(
            self.client.get(route("work_list"), {"q": "метка%_"}).status_code, 403
        )
