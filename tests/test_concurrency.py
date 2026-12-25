"""Конкурентные проверки PostgreSQL в одноразовом контуре CI."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.contrib.auth import get_user_model
from django.db import close_old_connections, connections
from django.test import Client, TransactionTestCase
from django.utils import timezone

from activity.models import (
    Request,
    RequestStatus,
    Work,
    WorkEntry,
    WorkKind,
    WorkStatus,
)
from catalogs.models import Direction, OperationKind

from .test_workflows import REGULAR, actor, route


class ConcurrentTransitions(TransactionTestCase):
    """Проверяем результат конкурирующих переходов, а не их порядок."""

    def setUp(self):
        self.a = actor("a", *REGULAR)
        self.b = actor("b", *REGULAR)
        direction = Direction.objects.create(code="d", name="ПЛ")
        kind = OperationKind.objects.create(
            direction=direction, code="k", name="Исправление"
        )
        self.work = Work.objects.create(
            direction=direction, operation_kind=kind, creator=self.a
        )

    def race(self, actions):
        barrier = Barrier(len(actions))

        def post(action):
            uid, url, data = action
            close_old_connections()
            try:
                client = Client()
                client.force_login(get_user_model().objects.get(pk=uid))
                barrier.wait(timeout=15)
                return client.post(url, data).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=len(actions)) as executor:
            return list(executor.map(post, actions))

    def test_claim_once(self):
        statuses = self.race(
            [
                (user.pk, route("work_claim", self.work.pk), {"anchor": 0})
                for user in (self.a, self.b)
            ]
        )
        self.assertCountEqual(statuses, [302, 409])
        self.work.refresh_from_db()
        self.assertIn(self.work.assignee_id, [self.a.pk, self.b.pk])
        self.assertEqual(self.work.entries.filter(kind=WorkKind.ASSIGNED).count(), 1)

    def test_complete_and_request_creation_cannot_leave_pending_on_closed(self):
        self.work.assignee = self.a
        self.work.save(update_fields=["assignee"])
        self.race(
            [
                (
                    self.a.pk,
                    route("work_complete", self.work.pk),
                    {"text": "Итог", "anchor": 0},
                ),
                (
                    self.b.pk,
                    route("request_create", self.work.pk),
                    {
                        "recipient": "Отдел",
                        "subject": "Запрос",
                        "due_date": timezone.localdate().isoformat(),
                    },
                ),
            ]
        )
        self.work.refresh_from_db()
        pending = self.work.requests.filter(status=RequestStatus.PENDING).exists()
        self.assertTrue(self.work.status == WorkStatus.OPEN or not pending)
        self.assertTrue(pending or self.work.status == WorkStatus.COMPLETED)

    def test_complete_and_sufficiency_correction_are_consistent(self):
        self.work.assignee = self.a
        self.work.save(update_fields=["assignee"])
        item = Request.objects.create(
            work=self.work,
            created_by=self.a,
            recipient="Отдел",
            subject="Ответ",
            due_date=timezone.localdate(),
            status=RequestStatus.FULFILLED,
        )
        fact = WorkEntry.objects.create(
            work=self.work,
            actor=self.a,
            request=item,
            kind=WorkKind.FULFILLED,
            text="Ответ",
        )
        self.race(
            [
                (
                    self.a.pk,
                    route("work_complete", self.work.pk),
                    {"text": "Итог", "anchor": 0},
                ),
                (
                    self.a.pk,
                    route("request_correct", self.work.pk, item.pk),
                    {"text": "Ответ недостаточен", "anchor": fact.pk},
                ),
            ]
        )
        self.work.refresh_from_db()
        item.refresh_from_db()
        self.assertIn(
            (self.work.status, item.status),
            [
                (WorkStatus.COMPLETED, RequestStatus.FULFILLED),
                (WorkStatus.OPEN, RequestStatus.PENDING),
            ],
        )
