"""Отдельная сравнительная проба.

Запускать через manage.py shell на новой изолированной локальной БД.
Использовать один и тот же скрипт для P1 и P2 последовательно на одной машине.
Реальные файлы и эксплуатационные данные не используются.
"""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from math import ceil
from statistics import median
from time import perf_counter

from django.apps import apps
from django.db import connection, connections
from django.test import Client

from activity.models import Work, WorkDocument
from catalogs.models import (
    Department,
    DocumentKind,
    Employee,
    Equipment,
    OperationKind,
    Organization,
)
from documents.models import Document
from tests.test_workflows import REGULAR, actor, route


def main():
    if (
        os.environ.get("VEQTA_NF_ENV") != "isolated"
        or os.environ.get("DB_PORT") != "55544"
    ):
        raise RuntimeError("Only isolated local port 55544")
    with connection.cursor() as cur:
        cur.execute("SELECT current_database(), current_user")
        if cur.fetchone() != ("veqta_dev", "veqta_dev_migrator"):
            raise RuntimeError("Unexpected local database or role")
    if Work.objects.exists() or Document.objects.exists() or Employee.objects.exists():
        raise RuntimeError("Fresh synthetic database required")

    clients, users = [], []
    for i in range(4):
        user = actor(
            f"comparative-{i}",
            *REGULAR,
            "read_control",
            "view_employee",
            "view_equipment",
        )
        client = Client()
        client.force_login(user)
        clients.append(client)
        users.append(user)
    op = OperationKind.objects.get(code="timesheet_operations")
    kind = DocumentKind.objects.get(code="memo")
    org = Organization.objects.create(name="Probe organization")
    site = Department.objects.create(name="Probe division")
    people = Employee.objects.bulk_create(
        [
            Employee(
                organization=org,
                department=site,
                personnel_number=f"P{i:05}",
                full_name=f"Probe person {i:05}",
            )
            for i in range(9500)
        ],
        batch_size=500,
    )
    Equipment.objects.bulk_create(
        [
            Equipment(
                name=f"Probe equipment {i:05}",
                inv_number=f"E{i:05}",
                organization=org,
                department=site,
            )
            for i in range(3100)
        ],
        batch_size=500,
    )
    p2 = "action" in {field.name for field in Work._meta.fields}
    root = None
    prev = 0
    for size in (100, 1000, 10000):
        works = Work.objects.bulk_create(
            [
                Work(
                    direction=op.direction,
                    operation_kind=op,
                    creator=users[i % 4],
                    assignee=users[i % 4],
                    description=f"COMPARE {i:05}",
                )
                for i in range(prev, size)
            ],
            batch_size=500,
        )
        docs = Document.objects.bulk_create(
            [
                Document(
                    direction=op.direction,
                    operation_kind=op,
                    document_kind=kind,
                    registrar=users[i % 4],
                    file=f"synthetic/{i}",
                    original_name=f"COMPARE-{i:05}.txt",
                    sha256="0" * 64,
                    size_bytes=1,
                )
                for i in range(prev, size)
            ],
            batch_size=500,
        )
        WorkDocument.objects.bulk_create(
            [
                WorkDocument(work=w, document=d, purpose="basis")
                for w, d in zip(works, docs)
            ],
            batch_size=500,
        )
        if p2:
            subject_model = apps.get_model("activity", "WorkSubject")
            link_model = apps.get_model("activity", "WorkEmployee")
            mapping_model = apps.get_model("activity", "WorkEmployeeSubject")
            # По 15 назначений на работу: один частый объект и четырнадцать сменяемых.
            for offset in range(0, len(works), 200):
                group = works[offset : offset + 200]
                subjects = subject_model.objects.bulk_create(
                    [
                        subject_model(work=w, code=code)
                        for w in group
                        for code in ("ts_hours", "ts_unpaid_leave")
                    ]
                )
                subject_by = {(s.work_id, s.code): s for s in subjects}
                addresses = link_model.objects.bulk_create(
                    [
                        link_model(
                            work=w,
                            employee=people[
                                0 if j == 0 else 1 + (w.pk * 14 + j) % 9499
                            ],
                        )
                        for w in group
                        for j in range(15)
                    ],
                    batch_size=500,
                )
                mapping_model.objects.bulk_create(
                    [
                        mapping_model(
                            link=link,
                            subject=subject_by[
                                link.work_id,
                                "ts_hours" if i % 2 == 0 else "ts_unpaid_leave",
                            ],
                            period_start="2026-12-01",
                            period_end="2026-12-02",
                        )
                        for i, link in enumerate(addresses)
                    ],
                    batch_size=500,
                )
            # Отдельный редкий объект не использован выше; неверный период даёт ноль совпадений.
        prev = size
        root = root or works[0]
        cases = {
            "work_list": (route("work_list"), {"scope": "all"}),
            "document_list": (route("document_list"), {}),
            "work_search": (route("work_list"), {"scope": "all", "q": "COMPARE"}),
            "document_search": (route("document_list"), {"q": "COMPARE"}),
            "archive_selector": (route("attachment_create", root.pk, "basis"), {}),
            "control": (route("control"), {}),
        }
        if p2:
            cases.update(
                {
                    "address_high": (
                        route("work_list"),
                        {
                            "scope": "all",
                            "employee_id": people[0].pk,
                            "subject_code": "ts_hours",
                        },
                    ),
                    "address_low": (
                        route("work_list"),
                        {
                            "scope": "all",
                            "employee_id": people[-1].pk,
                            "subject_code": "ts_hours",
                        },
                    ),
                    "address_zero": (
                        route("work_list"),
                        {
                            "scope": "all",
                            "employee_id": people[0].pk,
                            "subject_code": "ts_hours",
                            "period_start": "2025-01-01",
                            "period_end": "2025-01-01",
                        },
                    ),
                    "picker": (
                        "/catalogs/card-options/employees/",
                        {"q": "Probe person"},
                    ),
                }
            )
            from activity.queries import work_filters

            for case in ("address_high", "address_low", "address_zero"):
                qs = work_filters(
                    Work.objects.all(),
                    {
                        **cases[case][1],
                        "employee_id": int(cases[case][1]["employee_id"]),
                    },
                    users[0],
                )
                # HTTP проверяет реальные даты формы; прямой запрос нужен только для точного плана.
                print(
                    "NF_PLAN",
                    case,
                    size,
                    qs.explain(analyze=True, buffers=True),
                    flush=True,
                )
        for name, (url, params) in cases.items():

            def measure(index, url=url, params=params, name=name, size=size):
                count = 0

                def wrapper(execute, sql, sql_params, many, context):
                    nonlocal count
                    count += 1
                    return execute(sql, sql_params, many, context)

                try:
                    with connection.execute_wrapper(wrapper):
                        t = perf_counter()
                        response = clients[index].get(url, params)
                        elapsed = (perf_counter() - t) * 1000
                    assert response.status_code == 200, (name, response.status_code)
                    if name in (
                        "work_list",
                        "document_list",
                        "work_search",
                        "document_search",
                    ):
                        assert f"Найдено: {size} ·".encode() in response.content, (
                            name,
                            size,
                        )
                    if name == "picker":
                        assert len(response.json()["results"]) <= 40
                    return [round(elapsed, 2), count, len(response.content)]
                finally:
                    connections.close_all()

            for concurrency in (1, 4):
                samples = []
                with ThreadPoolExecutor(max_workers=concurrency) as pool:
                    for _ in range(2):
                        list(pool.map(measure, range(concurrency)))
                    for _ in range(3):
                        # Отдельный поток на клиента; 16 замеров в сумме за повтор.
                        for _ in range(16 // concurrency):
                            samples.extend(pool.map(measure, range(concurrency)))
                times = sorted(row[0] for row in samples)
                print(
                    "NF_COMPARE "
                    + json.dumps(
                        {
                            "p2": p2,
                            "rows": size,
                            "path": name,
                            "clients": concurrency,
                            "median_ms": round(median(times), 2),
                            "p95_ms": times[ceil(0.95 * len(times)) - 1],
                            "queries": sorted({row[1] for row in samples}),
                            "samples": samples,
                        }
                    ),
                    flush=True,
                )


main()
