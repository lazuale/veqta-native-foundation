"""Проверка: устаревшая форма не перезаписывает принятые правки и не дополняет историю."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from types import SimpleNamespace

from django.db import close_old_connections, connections
from django.test import Client, TestCase, TransactionTestCase
from django.utils import timezone

from activity.history_display import change_lines
from activity.models import Priority, Purpose, Request, Work, WorkStatus
from catalogs.models import (
    Department,
    Direction,
    DocumentKind,
    Employee,
    Equipment,
    OperationKind,
    Organization,
)
from documents.models import Document

from .test_workflows import REGULAR, actor, route


def token(client, url, **headers):
    response = client.get(url, **headers)
    assert response.status_code == 200
    # Проверка исходного поведения работает и на старой ревизии без токена.
    form = response.context["form"]
    return form["edit_token"].value() if "edit_token" in form.fields else ""


class EditFixtures:
    def setUp(self):
        self.a = actor("editor-a", *REGULAR, "manage_work", "correct_archive")
        self.b = actor("editor-b", *REGULAR, "manage_work", "correct_archive")
        self.direction = Direction.objects.create(code="edit", name="Edit")
        self.operation = OperationKind.objects.create(
            direction=self.direction, code="edit", name="Edit"
        )
        self.kind = DocumentKind.objects.create(code="edit", name="Edit")
        self.org = Organization.objects.create(name="Organization")
        Employee.objects.create(
            full_name="Synthetic organization",
            personnel_number="synthetic",
            organization=self.org,
        )
        self.work = Work.objects.create(
            direction=self.direction,
            operation_kind=self.operation,
            creator=self.a,
            assignee=self.a,
        )
        self.doc = Document.objects.create(
            direction=self.direction,
            operation_kind=self.operation,
            document_kind=self.kind,
            registrar=self.a,
            file="synthetic/edit.txt",
            original_name="edit.txt",
            sha256="0" * 64,
            size_bytes=1,
            number="original",
        )
        self.item = Request.objects.create(
            work=self.work,
            created_by=self.a,
            recipient="Department",
            subject="Request",
            due_date=timezone.localdate(),
        )
        self.client.force_login(self.a)
        self.other = Client()
        self.other.force_login(self.b)
        self.work_url = route("work_edit", self.work.pk)
        self.doc_url = route("document_edit", self.doc.pk)
        self.control_url = route("request_control", self.work.pk, self.item.pk)

    def work_data(self, **overrides):
        return {
            "direction": self.direction.pk,
            "operation_kind": self.operation.pk,
            "description": "",
            "priority": "normal",
            **overrides,
        }

    def doc_data(self, **overrides):
        return {
            "direction": self.direction.pk,
            "operation_kind": self.operation.pk,
            "document_kind": self.kind.pk,
            "number": "original",
            "reason": "Correction",
            **overrides,
        }

    def request_data(self, **overrides):
        return {
            "due_date": self.item.due_date.isoformat(),
            "next_check_at": "",
            "text": "Control change",
            **overrides,
        }


class EditConflicts(EditFixtures, TestCase):
    def assert_stale(self, response):
        self.assertContains(response, "Действие не выполнено", status_code=409)
        self.assertContains(response, "Открыть актуальную карточку", status_code=409)

    def test_document_two_editors_and_fresh_retry(self):
        a = token(self.client, self.doc_url)
        b = token(self.other, self.doc_url)
        self.assertEqual(
            self.client.post(
                self.doc_url, self.doc_data(edit_token=a, document_date="2026-12-01")
            ).status_code,
            302,
        )
        history = list(self.doc.entries.values())
        self.assert_stale(
            self.other.post(
                self.doc_url, self.doc_data(edit_token=b, context_note="second")
            )
        )
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.number, "original")
        self.assertEqual(self.doc.document_date.isoformat(), "2026-12-01")
        self.assertEqual(self.doc.context_note, "")
        self.assertEqual(list(self.doc.entries.values()), history)
        self.assertEqual(
            self.other.post(
                self.doc_url,
                self.doc_data(
                    edit_token=token(self.other, self.doc_url),
                    document_date="2026-12-01",
                    context_note="second",
                ),
            ).status_code,
            302,
        )
        self.doc.refresh_from_db()
        self.assertEqual(
            (self.doc.number, self.doc.context_note), ("original", "second")
        )

    def test_work_two_editors_and_m2m(self):
        a = token(self.client, self.work_url)
        b = token(self.other, self.work_url)
        self.assertEqual(
            self.client.post(
                self.work_url,
                self.work_data(edit_token=a, organizations=[self.org.pk]),
            ).status_code,
            302,
        )
        history = list(self.work.entries.values())
        self.assert_stale(
            self.other.post(
                self.work_url, self.work_data(edit_token=b, description="second")
            )
        )
        self.work.refresh_from_db()
        self.assertEqual(list(self.work.organizations.all()), [self.org])
        self.assertEqual(self.work.description, "")
        self.assertEqual(list(self.work.entries.values()), history)

    def test_request_control_two_editors(self):
        a = token(self.client, self.control_url)
        headers = {"HTTP_HX_REQUEST": "true", "HTTP_HX_TARGET": "action-panel-content"}
        b = token(self.other, self.control_url, **headers)
        due = self.item.due_date + timedelta(days=3)
        self.assertEqual(
            self.client.post(
                self.control_url, self.request_data(edit_token=a, due_date=due)
            ).status_code,
            302,
        )
        history = list(self.item.entries.values())
        response = self.other.post(
            self.control_url,
            self.request_data(
                edit_token=b,
                next_check_at=timezone.localtime(
                    timezone.now() + timedelta(days=1)
                ).strftime("%Y-%m-%dT%H:%M"),
            ),
            **headers,
        )
        self.assert_stale(response)
        self.assertContains(response, "offcanvas-header", status_code=409)
        self.assertNotContains(response, "<html", status_code=409)
        self.item.refresh_from_db()
        self.assertEqual(self.item.due_date, due)
        self.assertIsNone(self.item.next_check_at)
        self.assertEqual(list(self.item.entries.values()), history)

    def test_missing_tampered_and_wrong_object_tokens(self):
        other_work = Work.objects.create(
            direction=self.direction,
            operation_kind=self.operation,
            creator=self.a,
            assignee=self.a,
        )
        for bad in (
            "",
            "tampered",
            token(self.client, route("work_edit", other_work.pk)),
        ):
            with self.subTest(bad=bad):
                self.assert_stale(
                    self.client.post(
                        self.work_url, self.work_data(edit_token=bad, description="bad")
                    )
                )
                self.work.refresh_from_db()
                self.assertEqual(self.work.description, "")
                self.assertFalse(self.work.entries.exists())

    def test_work_state_change_invalidates_edit(self):
        old = token(self.client, self.work_url)
        Work.objects.filter(pk=self.work.pk).update(status=WorkStatus.COMPLETED)
        self.assert_stale(
            self.client.post(
                self.work_url,
                self.work_data(edit_token=old, description="bad", reason="Correction"),
            )
        )
        self.work.refresh_from_db()
        self.assertEqual(
            (self.work.status, self.work.description), (WorkStatus.COMPLETED, "")
        )

    def test_valid_token_retries_and_noop_do_not_create_history(self):
        old = token(self.client, self.work_url)
        self.assertTrue(old)
        self.assertEqual(
            self.client.post(
                self.work_url, self.work_data(edit_token=old, direction="")
            ).status_code,
            200,
        )
        self.assertFalse(self.work.entries.exists())
        self.assertEqual(
            self.client.post(self.work_url, self.work_data(edit_token=old)).status_code,
            302,
        )
        self.assertFalse(self.work.entries.exists())
        self.assertEqual(token(self.client, self.work_url), old)
        self.assertEqual(
            self.client.post(
                self.work_url, self.work_data(edit_token=old, description="accepted")
            ).status_code,
            302,
        )
        self.assertEqual(self.work.entries.count(), 1)

    def test_permission_checked_before_token(self):
        old = token(self.client, self.doc_url)
        restricted = actor("editor-restricted", *REGULAR)
        self.other.force_login(restricted)
        self.assertEqual(
            self.other.post(self.doc_url, self.doc_data(edit_token=old)).status_code,
            403,
        )
        self.assertFalse(self.doc.entries.exists())


class ConcurrentEdits(EditFixtures, TransactionTestCase):
    def test_concurrent_posts_serialize_before_token_check(self):
        for url, data, obj, history in (
            (
                self.work_url,
                self.work_data(description="concurrent"),
                self.work,
                self.work.entries,
            ),
            (
                self.doc_url,
                self.doc_data(context_note="concurrent"),
                self.doc,
                self.doc.entries,
            ),
            (
                self.control_url,
                self.request_data(due_date=self.item.due_date + timedelta(days=7)),
                self.item,
                self.item.entries,
            ),
        ):
            with self.subTest(url=url):
                tokens = [token(self.client, url), token(self.other, url)]
                barrier = Barrier(2)

                def submit(client, edit_token, barrier, url, data):
                    close_old_connections()
                    try:
                        barrier.wait(timeout=15)
                        return client.post(
                            url, {**data, "edit_token": edit_token}
                        ).status_code
                    finally:
                        connections.close_all()

                with ThreadPoolExecutor(max_workers=2) as pool:
                    results = [
                        pool.submit(submit, client, edit_token, barrier, url, data)
                        for client, edit_token in zip(
                            (self.client, self.other), tokens, strict=True
                        )
                    ]
                    self.assertEqual(
                        sorted(result.result(timeout=30) for result in results),
                        [302, 409],
                    )
                obj.refresh_from_db()
                self.assertEqual(history.count(), 1)


class HistoryBatch(TestCase):
    def test_distinct_and_missing_references_are_resolved_in_one_query(self):
        orgs = [
            Organization.objects.create(name=f"Organization {i}") for i in range(40)
        ]
        rows = [
            SimpleNamespace(
                changes={
                    "organizations": {
                        "before": [orgs[i].pk, -1],
                        "after": [orgs[i + 20].pk],
                    }
                }
            )
            for i in range(20)
        ]
        with self.assertNumQueries(1):
            change_lines(rows)
        for i, row in enumerate(rows):
            self.assertEqual(
                row.change_lines,
                [
                    f"Организации: {orgs[i].name}, Недоступное значение → {orgs[i + 20].name}"
                ],
            )

    def test_multimodel_order_labels_dates_and_acl(self):
        org = Organization.objects.create(name="Organization")
        direction = Direction.objects.create(
            allows_direct=True, code="history", name="Direction"
        )
        now = timezone.now().replace(second=0, microsecond=0)
        changes = {
            "organizations": {"before": [], "after": [-1, org.pk]},
            "direction": {"before": direction.pk, "after": -1},
            "priority": {"before": Priority.NORMAL, "after": Priority.CRITICAL},
            "purpose": {"before": Purpose.BASIS, "after": Purpose.RESULT},
            "next_check_at": {"before": None, "after": now.isoformat()},
            "description": {"before": "", "after": "Correction"},
            "unknown": {"before": None, "after": "value"},
        }
        row = SimpleNamespace(changes=changes)
        expected = [
            "Организации: — → Недоступное значение, Organization",
            "Направление: Direction → Недоступное значение",
            f"Приоритет: {Priority.NORMAL.label} → {Priority.CRITICAL.label}",
            f"Назначение: {Purpose.BASIS.label} → {Purpose.RESULT.label}",
            f"Следующий контроль: — → {timezone.localtime(now).strftime('%d.%m.%Y %H:%M')}",
            "Пояснение: — → Correction",
            "unknown: — → value",
        ]
        for show_docs in (True, False):
            with self.subTest(show_docs=show_docs), self.assertNumQueries(2):
                change_lines(iter([row]), show_docs=show_docs)
                self.assertEqual(
                    row.change_lines,
                    expected if show_docs else expected[:3] + expected[4:],
                )

    def test_empty_references_do_not_query_database(self):
        row = SimpleNamespace(changes={"departments": {"before": [], "after": None}})
        with self.assertNumQueries(0):
            change_lines([row])
        self.assertEqual(row.change_lines, ["Подразделения: — → —"])

    def test_address_history_batches_only_permitted_objects(self):
        org = Organization.objects.create(name="Historical organization")
        department = Department.objects.create(name="Historical department")
        employee = Employee.objects.create(
            full_name="Historical employee", personnel_number="H1", organization=org
        )
        equipment = Equipment.objects.create(
            name="Restricted equipment", organization=org, department=department
        )
        snapshot = {
            "subjects": [{"code": "ts_hours"}],
            "employees": [
                {
                    "object_id": employee.pk,
                    "organization_at_id": org.pk,
                    "department_at_id": department.pk,
                    "affiliation_on": "2026-01-01",
                    "origin": "context",
                    "subjects": [
                        {
                            "code": "ts_hours",
                            "period_start": "2026-01-01",
                            "period_end": "2026-01-02",
                            "origin": "context",
                        }
                    ],
                }
            ],
            "equipment": [{"object_id": equipment.pk, "subjects": []}],
        }
        rows = [
            SimpleNamespace(
                changes={"card_context_v2": {"before": None, "after": snapshot}}
            )
            for _ in range(20)
        ]
        for permissions, queries in (
            ((), 0),
            (("view_employee",), 3),
            (("view_employee", "view_equipment"), 4),
        ):
            user = actor("history-" + str(queries), *permissions)
            user.get_all_permissions()
            with self.subTest(permissions=permissions), self.assertNumQueries(queries):
                change_lines(rows, user=user)
            line = rows[0].change_lines[0]
            self.assertTrue(all(row.change_lines == [line] for row in rows))
            self.assertIn("Отработанные часы", line)
            if "view_employee" in permissions:
                self.assertIn(
                    f"{employee} (контекст) · {org} · {department} · 2026-01-01"
                    " · Отработанные часы (контекст) [2026-01-01–2026-01-02]",
                    line,
                )
            else:
                self.assertNotIn(str(employee), line)
                self.assertNotIn(str(org), line)
                self.assertNotIn(str(department), line)
            if "view_equipment" in permissions:
                self.assertIn(str(equipment), line)
            else:
                self.assertNotIn(str(equipment), line)

    def test_address_history_skips_false_ids_and_restricted_affiliations(self):
        user = actor("history-false-ids", "view_employee")
        user.get_all_permissions()
        row = SimpleNamespace(
            changes={
                "card_context_v2": {
                    "before": {
                        "employees": [
                            {
                                "object_id": 0,
                                "organization_at_id": 0,
                                "department_at_id": None,
                            }
                        ],
                        "equipment": [
                            {
                                "object_id": 100,
                                "organization_at_id": 200,
                                "department_at_id": 300,
                            }
                        ],
                    },
                    "after": None,
                }
            }
        )
        with self.assertNumQueries(0):
            change_lines([row], user=user)
        self.assertEqual(
            row.change_lines, ["Предметный контекст: Недоступное значение → —"]
        )
