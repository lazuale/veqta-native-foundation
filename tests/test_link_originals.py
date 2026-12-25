"""Пакетные связи: уникальность, транзакции и конкурирующие действия."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError, close_old_connections, connections, transaction
from django.test import Client, TransactionTestCase

from activity.models import Purpose, Work, WorkDocument, WorkKind, WorkStatus
from activity.originals import link_originals
from catalogs.models import Direction, DocumentKind, OperationKind
from documents.models import Document

from .test_workflows import REGULAR, actor, route


class LinkOriginalsTests(TransactionTestCase):
    def setUp(self):
        self.a = actor("link-writer-a", *REGULAR)
        self.b = actor("link-writer-b", *REGULAR)
        self.direction = Direction.objects.create(code="link", name="ПЛ")
        self.operation = OperationKind.objects.create(
            direction=self.direction, code="link", name="Сверка"
        )
        kind = DocumentKind.objects.create(code="link", name="СЗ")
        self.docs = Document.objects.bulk_create(
            [
                Document(
                    direction=self.direction,
                    operation_kind=self.operation,
                    document_kind=kind,
                    registrar=self.a,
                    number=str(i),
                    file=f"synthetic/links/{i}",
                    original_name=f"{i}.pdf",
                    size_bytes=1,
                    sha256="0" * 64,
                )
                for i in range(100)
            ]
        )
        self.ids = [doc.pk for doc in self.docs]

    def work(self, status=WorkStatus.OPEN):
        return Work.objects.create(
            direction=self.direction,
            operation_kind=self.operation,
            creator=self.a,
            assignee=self.a,
            status=status,
        )

    @staticmethod
    def links(work, purpose):
        return list(
            work.attachments.filter(purpose=purpose)
            .order_by("pk")
            .values_list("document_id", flat=True)
        )

    @staticmethod
    def facts(work, kind):
        return [
            sorted(entry.documents.values_list("pk", flat=True))
            for entry in work.entries.filter(kind=kind).order_by("pk")
        ]

    def test_constant_query_budget_deduplication_order_and_purpose(self):
        work = self.work()
        originals = [self.docs[2], self.docs[0], self.docs[2], self.docs[1]]
        with transaction.atomic():
            locked = Work.objects.select_for_update().get(pk=work.pk)
            with self.assertNumQueries(2):
                link_originals(locked, originals, Purpose.MATERIAL)
            with self.assertNumQueries(2):
                link_originals(locked, self.docs, Purpose.MATERIAL)
            with self.assertNumQueries(1):
                link_originals(locked, reversed(self.docs), Purpose.MATERIAL)
            with self.assertNumQueries(2):
                link_originals(locked, self.docs[:2], Purpose.BASIS)
        self.assertEqual(
            self.links(work, Purpose.MATERIAL),
            [self.ids[2], self.ids[0], self.ids[1], *self.ids[3:]],
        )
        self.assertEqual(self.links(work, Purpose.BASIS), self.ids[:2])
        self.assertFalse(work.entries.exists())

    def test_empty_and_closed_work_do_not_write(self):
        for status in (WorkStatus.OPEN, WorkStatus.COMPLETED, WorkStatus.CANCELLED):
            work = self.work(status)
            documents = [] if work.is_open else self.docs
            with transaction.atomic():
                locked = Work.objects.select_for_update().get(pk=work.pk)
                with self.assertNumQueries(0):
                    link_originals(locked, documents, Purpose.MATERIAL)
            self.assertFalse(work.attachments.exists())

    def test_invalid_foreign_key_purpose_and_caller_rollback(self):
        work = self.work()
        for documents, purpose in (
            (self.docs[:2], "invalid"),
            ([self.docs[0], Document(pk=self.ids[-1] + 1000000)], Purpose.MATERIAL),
        ):
            with self.assertRaises(IntegrityError), transaction.atomic():
                locked = Work.objects.select_for_update().get(pk=work.pk)
                link_originals(locked, documents, purpose)
            self.assertFalse(work.attachments.exists())
        with (
            self.assertRaisesMessage(RuntimeError, "forced rollback"),
            transaction.atomic(),
        ):
            locked = Work.objects.select_for_update().get(pk=work.pk)
            link_originals(locked, self.docs, Purpose.MATERIAL)
            raise RuntimeError("forced rollback")
        self.assertFalse(work.attachments.exists())
        self.assertFalse(work.entries.exists())
        self.assertEqual(Document.objects.count(), 100)

    def test_http_note_history_and_later_failure_rolls_back_links(self):
        self.client.force_login(self.a)
        closed = self.work(WorkStatus.COMPLETED)
        data = {"text": "Поздняя запись", "documents": self.ids[:25]}
        response = self.client.post(route("work_note", closed.pk), data)
        self.assertEqual(response.status_code, 302)
        self.assertFalse(closed.attachments.exists())
        self.assertEqual(self.facts(closed, WorkKind.NOTE), [self.ids[:25]])

        work = self.work()
        with (
            patch("activity.work_views.record", side_effect=RuntimeError("test fault")),
            self.assertRaisesMessage(RuntimeError, "test fault"),
        ):
            self.client.post(route("work_note", work.pk), data)
        self.assertFalse(work.attachments.exists())
        self.assertFalse(work.entries.exists())
        response = self.client.post(route("work_note", work.pk), data)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(sorted(self.links(work, Purpose.MATERIAL)), self.ids[:25])
        self.assertEqual(self.facts(work, WorkKind.NOTE), [self.ids[:25]])

    def race(self, *actions):
        barrier = Barrier(len(actions))

        def invoke(action):
            uid, url, data = action
            close_old_connections()
            try:
                client = Client()
                client.force_login(get_user_model().objects.get(pk=uid))
                barrier.wait(timeout=15)
                return client.post(url, data).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(actions)) as pool:
            return tuple(pool.map(invoke, actions))

    def test_overlapping_notes_and_completion_are_serialized(self):
        for _ in range(4):
            work = self.work()
            url = route("work_note", work.pk)
            result = self.race(
                (self.a.pk, url, {"text": "А", "documents": self.ids[:25]}),
                (self.b.pk, url, {"text": "Б", "documents": self.ids[12:37]}),
            )
            self.assertEqual(result, (302, 302))
            self.assertEqual(sorted(self.links(work, Purpose.MATERIAL)), self.ids[:37])
            self.assertCountEqual(
                self.facts(work, WorkKind.NOTE), [self.ids[:25], self.ids[12:37]]
            )
            work = self.work()
            result = self.race(
                (
                    self.a.pk,
                    route("work_complete", work.pk),
                    {"anchor": 0, "text": "Готово", "documents": self.ids[:25]},
                ),
                (
                    self.b.pk,
                    route("work_note", work.pk),
                    {"text": "Действие", "documents": self.ids[12:37]},
                ),
            )
            self.assertEqual(result, (302, 302))
            work.refresh_from_db()
            self.assertEqual(work.status, WorkStatus.COMPLETED)
            self.assertEqual(sorted(self.links(work, Purpose.RESULT)), self.ids[:25])
            self.assertEqual(self.facts(work, WorkKind.COMPLETED), [self.ids[:25]])
            self.assertEqual(self.facts(work, WorkKind.NOTE), [self.ids[12:37]])
            expected = (
                self.ids[12:37]
                if work.entries.order_by("pk").first().kind == WorkKind.NOTE
                else []
            )
            self.assertEqual(sorted(self.links(work, Purpose.MATERIAL)), expected)
            self.assertEqual(
                WorkDocument.objects.filter(work=work).count(), 25 + len(expected)
            )
