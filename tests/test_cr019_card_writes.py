"""Проверки блокировки владельца и записи типизированных карточек при правках работ и документов."""

import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from queue import Queue
from threading import Barrier
from time import monotonic, sleep
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.db import close_old_connections, connection, connections, transaction
from django.test import Client, TransactionTestCase
from django.test.utils import CaptureQueriesContext

from activity.criteria import replace_criteria
from activity.models import Work
from catalogs.card_snapshot import normalize_payload, snapshot
from catalogs.card_writes import create_addresses
from catalogs.models import (
    Department,
    Direction,
    DocumentKind,
    Employee,
    Equipment,
    OperationKind,
    Organization,
)
from documents.criteria import replace_criteria as replace_document_criteria
from documents.models import Document

from .test_workflows import REGULAR, actor, fresh_edit_token, route


class TypedCardWrites(TransactionTestCase):
    def setUp(self):
        permissions = (
            *REGULAR,
            "manage_work",
            "correct_archive",
            "view_employee",
            "view_equipment",
        )
        self.user = actor("cr019-a", *permissions)
        self.other = actor("cr019-b", *permissions)
        self.direction = Direction.objects.create(code="cr019", name="Synthetic")
        self.operation, _ = OperationKind.objects.update_or_create(
            code="timesheet_operations",
            defaults={"direction": self.direction, "name": "Synthetic timesheet"},
        )
        self.direct, _ = Direction.objects.update_or_create(
            code="analytics",
            defaults={"name": "Synthetic direct", "allows_direct": True},
        )
        self.kind = DocumentKind.objects.create(code="cr019", name="Synthetic")
        org = Organization.objects.create(name="Synthetic CR019")
        self.people = Employee.objects.bulk_create(
            [
                Employee(
                    organization=org, full_name=f"Person {i}", personnel_number=f"P{i}"
                )
                for i in range(3)
            ]
        )
        department = Department.objects.create(name="Synthetic CR019")
        self.equipment = Equipment.objects.create(
            organization=org,
            department=department,
            name="Synthetic equipment",
            inv_number="CR019",
        )

    def owner(self, document):
        common = {"direction": self.direction, "operation_kind": self.operation}
        if document:
            return Document.objects.create(
                **common,
                document_kind=self.kind,
                registrar=self.user,
                file="synthetic/cr019",
                original_name="cr019.txt",
                sha256="a" * 64,
                size_bytes=1,
            )
        return Work.objects.create(**common, creator=self.user, assignee=self.user)

    def payload(self, person, document):
        origin = {"origin": "confirmed"} if document else {}
        payload = {
            "systems": "one_c",
            "discrepancies": [],
            "subjects": [{"code": "ts_hours", **origin}],
            "employees": [
                {
                    "object_id": person.pk,
                    "subjects": [{"code": "ts_hours", **origin}],
                    **origin,
                }
            ],
            "equipment": [
                {
                    "object_id": self.equipment.pk,
                    "subjects": [{"code": "ts_hours", **origin}],
                    **origin,
                }
            ],
        }
        if document:
            payload.update(systems_origin="confirmed", discrepancies_origin=None)
        else:
            payload.update(action="correct", personnel_effective_on=None)
        return normalize_payload(payload)

    def data(self, owner, payload, document):
        data = {
            "direction": owner.direction_id,
            "operation_kind": owner.operation_kind_id,
            "card_present": "True",
            "card_subjects": ["ts_hours"],
            "card_systems": "one_c",
            "card_employees": json.dumps(payload["employees"]),
            "card_equipment": json.dumps(payload["equipment"]),
        }
        if document:
            data.update(document_kind=self.kind.pk, reason="Correction")
        else:
            data.update(priority="normal", card_action="correct")
        return data

    def typed_ids(self, owner):
        result = []
        for name in ("subjects", "employee_links", "equipment_links"):
            manager = getattr(owner, name)
            result.append(sorted(manager.values_list("pk", flat=True)))
            if name != "subjects":
                mapping_ids = set(manager.values_list("subject_links__pk", flat=True))
                result.append(sorted(mapping_ids - {None}))
        return result

    def test_competing_typed_edits_preserve_winner_and_history(self):
        for document, replace, route_name in (
            (False, replace_criteria, "work_edit"),
            (True, replace_document_criteria, "document_edit"),
        ):
            with self.subTest(document=document):
                owner = self.owner(document)
                before = self.payload(self.people[0], document)
                replace(owner, before)
                url = route(route_name, owner.pk)
                clients = [Client(), Client()]
                for client, user in zip(clients, (self.user, self.other), strict=True):
                    client.force_login(user)
                tokens = [fresh_edit_token(client, url) for client in clients]
                self.assertEqual(tokens[0], tokens[1])
                payloads = [
                    self.payload(person, document) for person in self.people[1:]
                ]
                posts = [
                    {**self.data(owner, payload, document), "edit_token": token}
                    for payload, token in zip(payloads, tokens, strict=True)
                ]
                barrier = Barrier(2)

                def submit(client, post, *, barrier=barrier, url=url):
                    close_old_connections()
                    try:
                        barrier.wait(timeout=15)
                        return client.post(url, post).status_code
                    finally:
                        connections.close_all()

                with ThreadPoolExecutor(max_workers=2) as pool:
                    results = list(pool.map(submit, clients, posts))
                self.assertCountEqual(results, [302, 409])
                winner = results.index(302)
                loser = 1 - winner
                owner.refresh_from_db()
                self.assertEqual(snapshot(owner, document=document), payloads[winner])
                self.assertEqual(owner.entries.count(), 1)
                self.assertEqual(
                    owner.entries.get().changes["card_context_v2"],
                    {"before": before, "after": payloads[winner]},
                )
                # Повторная отправка устаревшей формы не меняет типизированные строки и историю.
                ids = self.typed_ids(owner)
                history = list(owner.entries.values().order_by("pk"))
                self.assertEqual(
                    clients[loser].post(url, posts[loser]).status_code, 409
                )
                self.assertEqual(self.typed_ids(owner), ids)
                self.assertEqual(list(owner.entries.values().order_by("pk")), history)
                posts[loser]["edit_token"] = fresh_edit_token(clients[loser], url)
                self.assertEqual(
                    clients[loser].post(url, posts[loser]).status_code, 302
                )
                owner.refresh_from_db()
                self.assertEqual(snapshot(owner, document=document), payloads[loser])
                self.assertEqual(owner.entries.count(), 2)
                self.assertEqual(
                    owner.entries.order_by("pk").last().changes["card_context_v2"],
                    {"before": payloads[winner], "after": payloads[loser]},
                )

    def test_writer_waits_for_owner_and_validates_current_classification(self):
        for document, replace in (
            (False, replace_criteria),
            (True, replace_document_criteria),
        ):
            with self.subTest(document=document):
                owner = self.owner(document)
                before = self.payload(self.people[0], document)
                replace(owner, before)
                invalid = self.payload(self.people[1], document)
                valid = deepcopy(before)
                valid.update(systems=None, subjects=[], employees=[], equipment=[])
                if document:
                    valid.update(systems_origin=None)
                else:
                    valid.update(action=None)
                # Устаревший экземпляр модели не должен разрешать исходную категорию.
                self.assertEqual(owner.operation_kind, self.operation)
                self.assertEqual(owner.direction, self.direction)
                started = Queue()

                def submit(
                    started=started, replace=replace, owner=owner, invalid=invalid
                ):
                    close_old_connections()
                    try:
                        with connection.cursor() as cursor:
                            cursor.execute("SELECT pg_backend_pid()")
                            started.put(cursor.fetchone()[0])
                        try:
                            replace(owner, invalid)
                        except ValidationError:
                            return "rejected"
                        return "accepted"
                    finally:
                        connections.close_all()

                with ThreadPoolExecutor(max_workers=1) as pool:
                    with transaction.atomic():
                        type(owner).objects.filter(pk=owner.pk).update(
                            direction=self.direct, operation_kind=None
                        )
                        current = type(owner).objects.get(pk=owner.pk)
                        with CaptureQueriesContext(connection) as trace:
                            replace(current, valid)
                        self.assertEqual(
                            sum(
                                'FROM "catalogs_direction"' in query["sql"]
                                for query in trace
                            ),
                            1,
                        )
                        future = pool.submit(submit)
                        pid = started.get(timeout=15)
                        deadline = monotonic() + 15
                        while True:
                            with connection.cursor() as cursor:
                                cursor.execute(
                                    "SELECT pg_backend_pid() = "
                                    "ANY(pg_blocking_pids(%s))",
                                    [pid],
                                )
                                blocked = cursor.fetchone()[0]
                            if blocked or future.done() or monotonic() >= deadline:
                                break
                            sleep(0.01)
                        self.assertTrue(blocked, "Writer did not wait on owner lock")
                    self.assertEqual(future.result(timeout=15), "rejected")
                owner.refresh_from_db()
                self.assertEqual(snapshot(owner, document=document), valid)
                self.assertIsNone(owner.operation_kind_id)
                self.assertEqual(owner.direction_id, self.direct.pk)
                self.assertFalse(owner.entries.exists())

    def test_operation_leaf_does_not_load_unused_direction(self):
        for document, replace in (
            (False, replace_criteria),
            (True, replace_document_criteria),
        ):
            with self.subTest(document=document):
                owner = self.owner(document)
                payload = self.payload(self.people[0], document)
                with CaptureQueriesContext(connection) as trace:
                    replace(owner, payload)
                self.assertFalse(
                    any('FROM "catalogs_direction"' in query["sql"] for query in trace)
                )
                self.assertEqual(
                    sum(
                        'FROM "catalogs_operationkind"' in query["sql"]
                        for query in trace
                    ),
                    1,
                )
                self.assertEqual(snapshot(owner, document=document), payload)

    def test_late_failure_rolls_back_all_typed_writes(self):
        for document, replace, module in (
            (False, replace_criteria, "activity.criteria"),
            (True, replace_document_criteria, "documents.criteria"),
        ):
            with self.subTest(document=document):
                owner = self.owner(document)
                before = self.payload(self.people[0], document)
                replace(owner, before)
                changed = self.payload(self.people[1], document)
                changed["systems"] = "mstroi"
                old_ids = self.typed_ids(owner)

                def fail_second(*args, **kwargs):
                    if args[4] == "equipment":
                        raise RuntimeError("Synthetic late failure")
                    return create_addresses(*args, **kwargs)

                with (
                    patch(f"{module}.create_addresses", side_effect=fail_second),
                    self.assertRaisesMessage(RuntimeError, "Synthetic late failure"),
                ):
                    replace(owner, changed)
                owner.refresh_from_db()
                self.assertEqual(snapshot(owner, document=document), before)
                self.assertEqual(self.typed_ids(owner), old_ids)
                self.assertFalse(owner.entries.exists())
