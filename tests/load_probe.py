"""Измерение чтения на синтетических объёмах после проверки восстановления в CI."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from hashlib import sha256
from math import ceil
from pathlib import Path
from statistics import median
from time import perf_counter

from django.db import connection, connections
from django.test import Client
from django.utils import timezone

from activity.models import Request, Work, WorkDocument, WorkEntry, WorkKind, WorkStatus
from activity.queries import work_search
from catalogs.models import Direction, DocumentKind, OperationKind, Organization
from documents.models import Document
from tests.test_workflows import actor, route


def main():
    if (
        os.environ.get("GITHUB_ACTIONS") != "true"
        or os.environ.get("VEQTA_NF_ENV") != "isolated"
        or os.environ.get("DB_PORT") != "55440"
    ):
        raise RuntimeError("Нагрузочная проба разрешена только в одноразовом CI.")
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), current_user")
        if cursor.fetchone() != ("veqta_dev", "veqta_dev_runtime"):
            raise RuntimeError("Неверная БД или роль.")

    clients = []
    users = []
    for i in range(4):
        user = actor(
            f"nf-load-{i}", "view_work", "view_document", "read_control", "change_work"
        )
        client = Client()
        client.force_login(user)
        users.append(user)
        clients.append(client)

    direction = Direction.objects.create(code="nf-load", name="Нагрузочная проба")
    operation = OperationKind.objects.create(
        direction=direction, code="nf-load", name="Сверка"
    )
    kind = DocumentKind.objects.create(code="nf-load", name="Отчёт")
    org = Organization.objects.create(name="Нагрузочная организация")
    today = timezone.localdate()
    common = {"direction": direction.pk, "organization": org.pk}
    scenarios = {
        "work_list": (route("work_list"), {"scope": "all", **common}),
        "work_search": (
            route("work_list"),
            {"scope": "all", "q": "NFLOAD", **common},
        ),
        "document_search": (route("document_list"), {"q": "NFLOAD", **common}),
        "control": (route("control"), common),
    }

    def measure(client, url, params, count):
        queries = 0

        def count_query(execute, sql, params, many, context):
            nonlocal queries
            queries += 1
            return execute(sql, params, many, context)

        try:
            with connection.execute_wrapper(count_query):
                started = perf_counter()
                response = client.get(url, params)
                elapsed = (perf_counter() - started) * 1000
            assert response.status_code == 200, response.status_code
            assert "Нагрузочная проба".encode() in response.content
            if count is not None:
                assert f"Найдено: {count} ·".encode() in response.content, count
            return elapsed, queries, len(response.content)
        finally:
            connections.close_all()

    previous = 0
    for target in (100, 1000, 10000):
        works = Work.objects.bulk_create(
            [
                Work(
                    direction=direction,
                    operation_kind=operation,
                    creator=users[i % 4],
                    assignee=users[i % 4],
                    status=WorkStatus.COMPLETED if i % 4 == 0 else WorkStatus.OPEN,
                    description=f"NFLOAD {i}",
                    due_date=today,
                )
                for i in range(previous, target)
            ],
            batch_size=500,
        )
        docs = Document.objects.bulk_create(
            [
                Document(
                    direction=direction,
                    operation_kind=operation,
                    document_kind=kind,
                    registrar=users[i % 4],
                    file=f"synthetic-load/{i}",
                    original_name=f"NFLOAD-{i}.pdf",
                    number=f"NFLOAD-{i}",
                    size_bytes=1,
                    sha256=sha256(b"x").hexdigest(),
                )
                for i in range(previous, target)
            ],
            batch_size=500,
        )
        # Только метаданные документов: проверка файлов выполнена до этой пробы.
        for model, relation in ((Work, works), (Document, docs)):
            through = model.organizations.through
            through.objects.bulk_create(
                [
                    through(
                        **{
                            f"{model._meta.model_name}_id": row.pk,
                            "organization_id": org.pk,
                        }
                    )
                    for row in relation
                ],
                batch_size=500,
            )
        WorkDocument.objects.bulk_create(
            [
                WorkDocument(work=w, document=d, purpose="material")
                for w, d in zip(works, docs)
            ],
            batch_size=500,
        )
        WorkEntry.objects.bulk_create(
            [
                WorkEntry(
                    work=w,
                    actor=w.creator,
                    kind=WorkKind.COMPLETED
                    if w.status == WorkStatus.COMPLETED
                    else WorkKind.CREATED,
                    text="NFLOAD",
                )
                for w in works
            ],
            batch_size=500,
        )
        Request.objects.bulk_create(
            [
                Request(
                    work=w,
                    created_by=w.creator,
                    recipient="Бухгалтерия",
                    subject="Сверка",
                    due_date=today,
                )
                for w in works
                if w.status == WorkStatus.OPEN
            ],
            batch_size=500,
        )
        previous = target
        if target == 10000:
            # План выборки поиска с теми же данными, до измерений HTTP.
            search = (
                work_search(
                    Work.objects.filter(
                        direction=direction, organizations=org, status=WorkStatus.OPEN
                    ),
                    "NFLOAD",
                    True,
                )
                .distinct()
                .order_by("-pk")
            )
            Path(os.environ["EVIDENCE"], "work-search-plan.json").write_text(
                search[:25].explain(format="json", analyze=True, buffers=True)
            )
        for name, (url, params) in scenarios.items():
            count = target if name == "document_search" else target - target // 4
            if name == "control":
                count = None
            measure(clients[0], url, params, count)  # Прогрев.
            samples = []
            with ThreadPoolExecutor(max_workers=4) as pool:
                for _ in range(4):
                    samples.extend(
                        pool.map(
                            partial(measure, url=url, params=params, count=count),
                            clients,
                        )
                    )
            times = sorted(row[0] for row in samples)
            print(
                json.dumps(
                    {
                        "works": target,
                        "documents": target,
                        "scenario": name,
                        "clients": 4,
                        "samples": len(samples),
                        "median_ms": round(median(times), 2),
                        "p95_ms": round(times[ceil(0.95 * len(times)) - 1], 2),
                        "max_ms": round(max(times), 2),
                        "queries_min": min(row[1] for row in samples),
                        "queries_max": max(row[1] for row in samples),
                        "html_bytes_max": max(row[2] for row in samples),
                    }
                ),
                flush=True,
            )


main()
