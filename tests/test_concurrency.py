"""Конкурентные проверки PostgreSQL в одноразовом контуре CI."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import close_old_connections, connection, connections, transaction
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
from catalogs import imports
from catalogs.models import CatalogImport, Direction, Employee, OperationKind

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


class ConcurrentCatalogImports(TransactionTestCase):
    """Проверяем одноразовое применение подтверждения на PostgreSQL."""

    def setUp(self):
        self.today = timezone.localdate()
        organization, position, root, department, employee, equipment = (
            uuid4() for _ in range(6)
        )
        files = {
            "Positions.csv": (f"extId;name\n{position};Водитель\n".encode()),
            "Units.csv": (
                "extId;code;name;parentExtId;orgExtId;orgName\n"
                f"{root};01;Корень;NULL;NULL;NULL\n"
                f"{department};02;Участок;{root};{organization};Организация\n"
            ).encode(),
            "Employees.csv": (
                "extId;tabNumber;name;schedule;positionExtId;unitExtId;orgExtId;orgName\n"
                f"{employee};001;Сотрудник;Вахта;{position};{department};{organization};Организация\n"
            ).encode(),
            "Equipment.csv": (
                "extId;name;type;govNumber;invNumber;unitExtId;orgExtId;orgName\n"
                f"{equipment};Машина;Самосвал;А001;42;NULL;NULL;NULL\n"
            ).encode(),
        }
        self.package = imports.parse_files(files)
        report = imports.accept(self.package, self.today)
        self.expected = imports.confirmation_digest(self.package, self.today, report)

    def test_same_confirmation_is_applied_only_once(self):
        barrier = Barrier(2)

        def apply():
            close_old_connections()
            try:
                barrier.wait(timeout=15)
                imports.accept(
                    self.package,
                    self.today,
                    apply=True,
                    expected=self.expected,
                )
                return "applied"
            except ValidationError:
                return "rejected"
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: apply(), range(2)))

        self.assertCountEqual(results, ["applied", "rejected"])
        self.assertEqual(CatalogImport.objects.count(), 1)
        self.assertEqual(Employee.objects.count(), 1)

    def test_catalog_advisory_lock_serializes_writers(self):
        lock_acquired = Event()
        release_lock = Event()

        def first_writer():
            close_old_connections()
            try:
                with transaction.atomic():
                    imports.lock_catalogs()
                    lock_acquired.set()
                    if not release_lock.wait(timeout=15):
                        raise TimeoutError("Не освобождена тестовая блокировка.")
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=1) as executor:
            first = executor.submit(first_writer)
            try:
                self.assertTrue(lock_acquired.wait(timeout=15))
                with transaction.atomic(), connection.cursor() as cursor:
                    cursor.execute("SELECT pg_try_advisory_xact_lock(%s)", [2026122204])
                    self.assertFalse(cursor.fetchone()[0])
            finally:
                release_lock.set()
            first.result(timeout=15)

        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SELECT pg_try_advisory_xact_lock(%s)", [2026122204])
            self.assertTrue(cursor.fetchone()[0])
