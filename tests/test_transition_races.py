"""Повторные парные гонки на реальных изолированных соединениях PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.contrib.auth import get_user_model
from django.db import close_old_connections, connections
from django.test import Client, TransactionTestCase
from django.utils import timezone

from activity.history import request_anchor
from activity.models import Request, RequestStatus, Work, WorkKind, WorkStatus
from catalogs.models import Direction, DocumentKind, OperationKind
from documents.models import Document

from .test_department_contracts import emit
from .test_workflows import REGULAR, actor, anchor, route


class RepeatedRaces(TransactionTestCase):
    """Повторяем парные действия с раздельными соединениями БД."""

    def setUp(self):
        self.a = actor("race-a", *REGULAR)
        self.b = actor("race-b", *REGULAR)
        self.direction = Direction.objects.create(code="race", name="Race")
        self.op = OperationKind.objects.create(
            direction=self.direction, code="race", name="Race"
        )
        kind = DocumentKind.objects.create(code="race", name="Race")
        self.doc = Document.objects.create(
            direction=self.direction,
            operation_kind=self.op,
            document_kind=kind,
            registrar=self.a,
            file="synthetic/race",
            original_name="race.txt",
            sha256="0" * 64,
            size_bytes=1,
        )

    def work(self, owner=None):
        return Work.objects.create(
            direction=self.direction,
            operation_kind=self.op,
            creator=self.a,
            assignee=owner,
        )

    def request(self, w):
        return Request.objects.create(
            work=w,
            created_by=self.a,
            recipient="Dept",
            subject="Race",
            due_date=timezone.localdate(),
        )

    def race(self, *actions):
        barrier = Barrier(len(actions))

        def invoke(action):
            uid, url, data = action
            close_old_connections()
            try:
                c = Client()
                c.force_login(get_user_model().objects.get(pk=uid))
                barrier.wait(timeout=15)
                return c.post(url, data).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(actions)) as pool:
            return tuple(pool.map(invoke, actions))

    def test_repeat_pairwise_races(self):
        outcomes = {}
        for i in range(8):
            w = self.work()
            result = self.race(
                *[
                    (u.pk, route("work_claim", w.pk), {"anchor": 0})
                    for u in (self.a, self.b)
                ]
            )
            self.assertCountEqual(result, [302, 409])
            self.assertEqual(w.entries.filter(kind=WorkKind.ASSIGNED).count(), 1)
            outcomes.setdefault("claim", []).append(result)
            w = self.work(self.a)
            result = self.race(
                (
                    self.a.pk,
                    route("work_complete", w.pk),
                    {"anchor": 0, "text": "done"},
                ),
                (
                    self.b.pk,
                    route("request_create", w.pk),
                    {
                        "recipient": "R",
                        "subject": "S",
                        "due_date": str(timezone.localdate()),
                    },
                ),
            )
            w.refresh_from_db()
            self.assertIn(
                (w.status, w.requests.filter(status=RequestStatus.PENDING).count()),
                [(WorkStatus.OPEN, 1), (WorkStatus.COMPLETED, 0)],
            )
            self.assertIn(result, [(302, 409), (200, 302)])
            outcomes.setdefault("complete-create", []).append(result)
            w = self.work(self.a)
            r = self.request(w)
            args = {
                "anchor": request_anchor(r),
                "assessment": "fulfilled",
                "text": "answer",
            }
            result = self.race(
                *[
                    (u.pk, route("request_answer", w.pk, r.pk), args)
                    for u in (self.a, self.b)
                ]
            )
            self.assertCountEqual(result, [302, 409])
            self.assertEqual(r.entries.filter(kind=WorkKind.FULFILLED).count(), 1)
            outcomes.setdefault("two-answers", []).append(result)
            w = self.work(self.a)
            r = self.request(w)
            result = self.race(
                (
                    self.a.pk,
                    route("work_cancel", w.pk),
                    {"anchor": anchor(w), "text": "cancel"},
                ),
                (
                    self.b.pk,
                    route("request_answer", w.pk, r.pk),
                    {
                        "anchor": request_anchor(r),
                        "assessment": "fulfilled",
                        "text": "answer",
                    },
                ),
            )
            w.refresh_from_db()
            r.refresh_from_db()
            self.assertEqual(w.status, WorkStatus.CANCELLED)
            self.assertIn(r.status, [RequestStatus.CANCELLED, RequestStatus.FULFILLED])
            self.assertIn(result, [(302, 302), (302, 409)])
            outcomes.setdefault("cancel-answer", []).append(result)
            w = self.work(self.a)
            result = self.race(
                *[
                    (
                        u.pk,
                        route("attachment_create", w.pk, "basis"),
                        {"document": self.doc.pk},
                    )
                    for u in (self.a, self.b)
                ]
            )
            self.assertEqual(result, (302, 302))
            self.assertEqual(w.attachments.count(), 1)
            self.assertEqual(w.entries.filter(kind=WorkKind.ATTACHED).count(), 1)
            outcomes.setdefault("duplicate-attach", []).append(result)
        emit("races", iterations=sum(map(len, outcomes.values())), outcomes=outcomes)
