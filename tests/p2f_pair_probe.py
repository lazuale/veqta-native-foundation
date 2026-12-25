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

from activity.models import Work
from catalogs.models import Direction, Employee, Organization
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
        return

    user = get_user_model().objects.get(username="nf-browser")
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
