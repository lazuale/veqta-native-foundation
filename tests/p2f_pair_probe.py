"""Paired HTTP/SQL read probe, only against CI's synthetic runtime database."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from math import ceil
from statistics import median
from time import perf_counter

from django.contrib.auth import get_user_model
from django.db import connection, connections
from django.test import Client

from activity.criteria import replace_criteria
from activity.history import record
from activity.models import Work, WorkKind
from activity.originals import inherited_criteria
from catalogs.card_snapshot import snapshot
from catalogs.models import (
    Direction,
    DocumentKind,
    Employee,
    OperationKind,
    Organization,
)
from documents.criteria import replace_criteria as replace_document_criteria
from documents.history import record_registration
from documents.models import Document
from tests.test_workflows import route


def main():
    if (
        os.environ.get("GITHUB_ACTIONS") != "true"
        or os.environ.get("VEQTA_NF_ENV") != "isolated"
        or os.environ.get("DB_PORT") != "55440"
    ):
        raise RuntimeError("Only isolated CI")
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), current_user")
        assert cursor.fetchone() == ("veqta_dev", "veqta_dev_runtime")

    direction = Direction.objects.get(code="nf-load")
    org = Organization.objects.get(name="Нагрузочная организация")
    user = get_user_model().objects.get(username="nf-browser")
    if os.environ.get("P2F_VARIANT") == "prepare":
        for count in (100, 1000):
            scope = Organization.objects.create(name=f"P2F synthetic scope {count}")
            for model in (Work, Document):
                ids = list(
                    model.objects.filter(direction=direction)
                    .order_by("pk")
                    .values_list("pk", flat=True)[:count]
                )
                assert len(ids) == count
                through = model.organizations.through
                through.objects.bulk_create(
                    [
                        through(
                            **{
                                f"{model._meta.model_name}_id": pk,
                                "organization_id": scope.pk,
                            }
                        )
                        for pk in ids
                    ]
                )
        people = list(
            Employee.objects.filter(personnel_number__startswith="LOAD").order_by("pk")[
                :100
            ]
        )
        assert len(people) == 100
        operation = OperationKind.objects.get(code="timesheet_operations")
        kind = DocumentKind.objects.get(code="memo")
        for count in (0, 1, 15, 100):
            work = Work.objects.create(
                creator=user,
                assignee=user,
                direction=operation.direction,
                operation_kind=operation,
                description=f"P2F-BACKEND-{count}",
            )
            payload = {
                "action": "correct",
                "systems": "one_c",
                "discrepancies": [],
                "personnel_effective_on": None,
                "subjects": [{"code": "ts_hours"}],
                "employees": [
                    {
                        "object_id": person.pk,
                        "subjects": [{"code": "ts_hours"}],
                    }
                    for person in people[:count]
                ],
                "equipment": [],
            }
            replace_criteria(work, payload)
            current = snapshot(work)
            record(
                work,
                user,
                WorkKind.CREATED,
                changes={"card_context_v2": {"before": None, "after": current}},
            )
            document = Document.objects.create(
                registrar=user,
                direction=operation.direction,
                operation_kind=operation,
                document_kind=kind,
                original_name=f"P2F-BACKEND-{count}.txt",
                file=f"synthetic-p2f/{count}",
                sha256="a" * 64,
                size_bytes=1,
            )
            replace_document_criteria(document, inherited_criteria(current))
            record_registration(document)
        return

    clients = [Client() for _ in range(4)]
    for client in clients:
        client.force_login(user)
    cases = []
    for size in (100, 1000, 10000):
        scope = (
            org
            if size == 10000
            else Organization.objects.get(name=f"P2F synthetic scope {size}")
        )
        common = {"direction": direction.pk, "organization": scope.pk}
        cases.extend(
            [
                ("work_list", size, route("work_list"), {"scope": "all", **common}),
                (
                    "work_search",
                    size,
                    route("work_list"),
                    {"scope": "all", "q": "NFLOAD", **common},
                ),
                (
                    "document_search",
                    size,
                    route("document_list"),
                    {"q": "NFLOAD", **common},
                ),
                ("control", size, route("control"), common),
            ]
        )
    employee = Employee.objects.get(personnel_number="P2-001")
    cases.extend(
        [
            (
                "employee_picker",
                10000,
                "/catalogs/card-options/employees/",
                {"q": "LOAD00"},
            ),
            ("new_work", 0, "/works/new/", {}),
            ("completed_work", 0, "/works/done/", {}),
            ("new_document", 0, "/documents/new/", {}),
            (
                "address_exact",
                1,
                route("work_list"),
                {
                    "scope": "all",
                    "employee_id": employee.pk,
                    "subject_code": "ts_hours",
                },
            ),
        ]
    )
    for count in (0, 1, 15, 100):
        work = Work.objects.get(description=f"P2F-BACKEND-{count}")
        document = Document.objects.get(original_name=f"P2F-BACKEND-{count}.txt")
        cases.extend(
            [
                ("work_edit", count, route("work_edit", work.pk), {}),
                ("work_detail", count, route("work_detail", work.pk), {}),
                ("document_edit", count, route("document_edit", document.pk), {}),
            ]
        )
    people = list(
        Employee.objects.filter(personnel_number__startswith="LOAD").order_by("pk")[
            :100
        ]
    )
    for person, count in ((people[0], 3), (people[-1], 1)):
        for mode in ("exact", "historical"):
            cases.append(
                (
                    f"address_{mode}_synthetic",
                    count,
                    route("work_list"),
                    {
                        "scope": "all",
                        "employee_id": person.pk,
                        "subject_code": "ts_hours",
                        "address_mode": "" if mode == "exact" else mode,
                    },
                )
            )
    for name, size, url, params in cases:

        def measure(index, url=url, params=params, name=name, size=size):
            queries = 0

            def count_query(execute, sql, sql_params, many, context):
                nonlocal queries
                queries += 1
                return execute(sql, sql_params, many, context)

            try:
                with connection.execute_wrapper(count_query):
                    started = perf_counter()
                    response = clients[index].get(url, params)
                    elapsed = (perf_counter() - started) * 1000
                assert response.status_code == 200, (name, response.status_code)
                if name in ("work_list", "work_search", "document_search"):
                    expected = size if name == "document_search" else size * 3 // 4
                    assert f"Найдено: {expected} ·".encode() in response.content, (
                        name,
                        expected,
                    )
                if name.endswith("_synthetic"):
                    assert f"Найдено: {size} ·".encode() in response.content
                if name == "employee_picker":
                    assert len(response.json()["results"]) == 40
                return [round(elapsed, 2), queries, len(response.content)]
            finally:
                connections.close_all()

        for concurrency in (1, 4):
            samples = []
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                list(pool.map(measure, range(concurrency)))
                for _ in range(12 // concurrency):
                    samples.extend(pool.map(measure, range(concurrency)))
            times = sorted(row[0] for row in samples)
            print(
                json.dumps(
                    {
                        "variant": os.environ["P2F_VARIANT"],
                        "round": int(os.environ["P2F_ROUND"]),
                        "scenario": name,
                        "size": size,
                        "clients": concurrency,
                        "p50": median(times),
                        "p95": times[ceil(0.95 * len(times)) - 1],
                        "samples": samples,
                    }
                ),
                flush=True,
            )


main()
