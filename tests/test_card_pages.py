"""Полный состав страниц карточек, разрешения и работа без JavaScript."""

from urllib.parse import parse_qs, urlsplit

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from activity.models import (
    Purpose,
    Request,
    RequestStatus,
    Work,
    WorkDocument,
    WorkEntry,
    WorkKind,
    WorkStatus,
)
from catalogs.models import Direction, DocumentKind, OperationKind
from documents.models import Document

from .test_workflows import REGULAR, actor, route


class CardPageTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = actor("card-pages", *REGULAR)
        cls.direction = Direction.objects.create(code="cp", name="ПЛ")
        cls.operation = OperationKind.objects.create(
            direction=cls.direction, code="cp", name="Сверка"
        )
        cls.kind = DocumentKind.objects.create(code="cp", name="СЗ")
        cls.work = cls.new_work()
        cls.completed = cls.new_work(status=WorkStatus.COMPLETED)
        cls.original = cls.document("original")
        cls.docs = Document.objects.bulk_create(
            [
                cls.document(str(i), save=False, supersedes=cls.original)
                for i in range(45)
            ]
        )
        cls.ids = [d.pk for d in cls.docs]
        WorkDocument.objects.bulk_create(
            [
                WorkDocument(work=w, document=d, purpose=purpose)
                for w in (cls.work, cls.completed)
                for d in cls.docs
                for purpose in (Purpose.BASIS, Purpose.MATERIAL)
            ]
        )
        cls.pending = Request.objects.bulk_create(
            [cls.request(f"pending-{i}", RequestStatus.PENDING) for i in range(45)]
        )
        cls.closed = Request.objects.bulk_create(
            [cls.request(f"closed-{i}", RequestStatus.FULFILLED) for i in range(45)]
        )
        cls.result = cls.fact(cls.completed, WorkKind.COMPLETED, cls.docs)
        cls.corrections = WorkEntry.objects.bulk_create(
            [
                WorkEntry(
                    work=cls.completed,
                    actor=cls.user,
                    kind=WorkKind.CORRECTION,
                    corrects=cls.result,
                    text=f"Correction {i}",
                )
                for i in range(45)
            ]
        )
        # Две большие записи на одной странице истории, каждая со своей пагинацией.
        cls.first = cls.fact(cls.work, WorkKind.NOTE, cls.docs)
        cls.second = cls.fact(cls.work, WorkKind.NOTE, cls.docs)
        cls.related = Work.objects.bulk_create(
            [cls.new_work(save=False) for _ in range(45)]
        )
        WorkDocument.objects.bulk_create(
            [
                WorkDocument(work=w, document=cls.original, purpose=Purpose.BASIS)
                for w in cls.related
            ]
        )

    @classmethod
    def new_work(cls, save=True, **kwargs):
        w = Work(
            direction=cls.direction,
            operation_kind=cls.operation,
            creator=cls.user,
            assignee=cls.user,
            **kwargs,
        )
        if save:
            w.save()
        return w

    @classmethod
    def document(cls, name, save=True, **kwargs):
        d = Document(
            direction=cls.direction,
            operation_kind=cls.operation,
            document_kind=cls.kind,
            registrar=cls.user,
            number=name,
            file=f"synthetic/card-pages/{name}",
            original_name=f"{name}.pdf",
            size_bytes=1,
            sha256="0" * 64,
            **kwargs,
        )
        if save:
            d.save()
        return d

    @classmethod
    def request(cls, text, status):
        return Request(
            work=cls.work,
            created_by=cls.user,
            recipient="Адресат",
            subject=text,
            due_date=timezone.localdate(),
            status=status,
        )

    @classmethod
    def fact(cls, work, kind, documents):
        entry = WorkEntry.objects.create(work=work, actor=cls.user, kind=kind)
        entry.documents.set(documents)
        return entry

    def setUp(self):
        self.client.force_login(self.user)

    def test_attachment_pages_keep_all_purposes_and_independent_requests(self):
        url = route("work_detail", self.work.pk)
        seen = []
        open_requests, closed_requests = [], []
        for number in (1, 2, 3):
            response = self.client.get(
                url,
                {
                    "attachments_page": number,
                    "pending_page": number,
                    "closed_page": number,
                },
            )
            self.assertEqual(response.status_code, 200)
            rows = response.context["attachments"]
            self.assertEqual(len(rows), 20 if number < 3 else 5)
            for row in rows:
                seen.append(row["document"].pk)
                self.assertEqual(
                    {link.purpose for link in row["links"]},
                    {Purpose.BASIS, Purpose.MATERIAL},
                )
            open_requests.extend(r.pk for r in response.context["pending"])
            closed_requests.extend(r.pk for r in response.context["closed_requests"])
            self.assertEqual(response.context["attachment_paging"].paginator.count, 45)
            self.assertContains(response, "Сначала закройте ожидаемые запросы")
        self.assertEqual(seen, self.ids)
        self.assertEqual(open_requests, [r.pk for r in self.pending])
        self.assertEqual(closed_requests, [r.pk for r in reversed(self.closed)])

    def test_nested_fact_pages_and_result_pages_are_independent(self):
        url = route("work_detail", self.work.pk)
        first, second = [], []
        for number in (1, 2, 3):
            response = self.client.get(
                url,
                {
                    f"fact_docs_{self.first.pk}": number,
                    f"fact_docs_{self.second.pk}": 4 - number,
                },
            )
            self.assertEqual(response.status_code, 200)
            history = {e.pk: e for e in response.context["page"]}
            first.extend(d.pk for d in history[self.first.pk].document_page)
            second.extend(d.pk for d in history[self.second.pk].document_page)
        self.assertEqual(first, self.ids)
        self.assertEqual(second, self.ids[40:] + self.ids[20:40] + self.ids[:20])
        url = route("work_detail", self.completed.pk)
        documents, corrections = [], []
        for number in (1, 2, 3):
            response = self.client.get(
                url, {"result_docs_page": number, "corrections_page": number, "page": 2}
            )
            self.assertEqual(response.status_code, 200)
            documents.extend(d.pk for d in response.context["result_documents"])
            corrections.extend(c.pk for c in response.context["result_corrections"])
            self.assertEqual(response.context["page"].number, 2)
        self.assertEqual(documents, self.ids)
        self.assertEqual(corrections, [c.pk for c in self.corrections])

    def test_document_pages_and_history_restore_and_safe_return(self):
        url = route("document_detail", self.original.pk)
        revisions, works = [], []
        origin = route("work_list") + "?scope=all"
        for number in (1, 2, 3):
            response = self.client.get(
                url, {"revisions_page": number, "works_page": number, "return": origin}
            )
            self.assertEqual(response.status_code, 200)
            revisions.extend(d.pk for d in response.context["revisions"])
            works.extend(w.pk for w in response.context["works"])
        self.assertEqual(revisions, self.ids)
        self.assertEqual(works, [w.pk for w in reversed(self.related)])
        data = {"works_page": 2, "revisions_page": 2, "return": origin}
        response = self.client.get(
            url, data, HTTP_HX_REQUEST="true", HTTP_HX_TARGET="document-card"
        )
        self.assertContains(response, 'id="document-card"')
        self.assertNotContains(response, "<html")
        query = parse_qs(urlsplit(response.context["works"].next_url).query)
        self.assertEqual(
            query, {"works_page": ["3"], "revisions_page": ["2"], "return": [origin]}
        )
        restored = self.client.get(
            url,
            data,
            HTTP_HX_REQUEST="true",
            HTTP_HX_TARGET="document-card",
            HTTP_HX_HISTORY_RESTORE_REQUEST="true",
        )
        self.assertContains(restored, "<html")
        response = self.client.get(
            url, {"works_page": "bad", "revisions_page": 999, "return": "//evil.test"}
        )
        self.assertEqual(response.context["works"].number, 1)
        self.assertEqual(response.context["revisions"].number, 3)
        self.assertNotIn("evil.test", response.context["works"].next_url)

    def test_permissions_are_not_widened_and_large_pages_are_bounded(self):
        url = route("work_detail", self.work.pk)
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(url)
        self.assertLess(len(queries), 40)
        self.assertLess(len(response.content), 300000)
        self.client.force_login(actor("card-work-only", "view_work"))
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(
                url, {"attachments_page": 2, f"fact_docs_{self.first.pk}": 2}
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["attachments"], [])
        self.assertNotContains(response, "fact-docs-")
        self.assertFalse(any('FROM "documents_document"' in q["sql"] for q in queries))
        self.client.force_login(actor("card-document-only", "view_document"))
        response = self.client.get(
            route("document_detail", self.original.pk), {"works_page": 2}
        )
        self.assertEqual(response.context["works"], ())
        self.assertNotContains(response, 'id="document-works"')

    def test_work_fragment_and_completion_gate_use_all_pending_requests(self):
        url = route("work_detail", self.work.pk)
        response = self.client.get(
            url,
            {"pending_page": 3, "attachments_page": 2},
            HTTP_HX_REQUEST="true",
            HTTP_HX_TARGET="work-card",
        )
        self.assertContains(response, 'id="work-card"')
        self.assertNotContains(response, "<html")
        self.assertContains(response, "Сначала закройте ожидаемые запросы")
        response = self.client.post(
            route("work_complete", self.work.pk), {"anchor": 0, "text": "Готово"}
        )
        self.assertEqual(response.status_code, 200)
        self.work.refresh_from_db()
        self.assertEqual(self.work.status, WorkStatus.OPEN)
