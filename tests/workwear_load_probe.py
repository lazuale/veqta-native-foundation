from django.db.models import Q

"""Синтетическая нагрузка СИЗ: только отдельная runtime-БД GitHub Actions."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from statistics import median
from threading import Event
from time import perf_counter
from tracemalloc import get_traced_memory, start, stop
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import connection, transaction
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from catalogs import imports
from catalogs.models import Employee, Organization, Position, WorkwearItem
from workwear.models import WorkwearRequest


def measured(action):
    queries = 0

    def count_query(execute, sql, params, many, context):
        nonlocal queries
        queries += 1
        return execute(sql, params, many, context)

    started = perf_counter()
    with connection.execute_wrapper(count_query):
        result = action()
    return result, round((perf_counter() - started) * 1000, 2), queries


def record(scenario, size, action, validate, repetitions=1):
    samples, queries, sizes = [], [], []
    for _ in range(repetitions):
        result, elapsed, count = measured(action)
        validate(result)
        samples.append(elapsed)
        queries.append(count)
        if hasattr(result, "content"):
            sizes.append(len(result.content))
    print(
        json.dumps(
            {
                "scenario": scenario,
                "size": size,
                "samples_ms": samples,
                "median_ms": median(samples),
                "max_ms": max(samples),
                "sql_calls": queries,
                "response_bytes": sizes,
            }
        ),
        flush=True,
    )


def record_card_resources(scenario, size, action, validate, repetitions=3):
    peaks, returned_rows = [], []

    def count_rows(execute, sql, params, many, context):
        result = execute(sql, params, many, context)
        cursor = context["cursor"]
        if cursor.description is not None and cursor.rowcount >= 0:
            returned_rows[-1] += cursor.rowcount
        return result

    # Separate runs keep allocation tracing out of latency samples.
    for _ in range(repetitions):
        returned_rows.append(0)
        start()
        try:
            with connection.execute_wrapper(count_rows):
                response = action()
            peaks.append(get_traced_memory()[1])
        finally:
            stop()
        validate(response)
        del response
    print(
        json.dumps(
            {
                "scenario": scenario,
                "size": size,
                "python_peak_bytes": peaks,
                "sql_returned_rows": returned_rows,
            }
        ),
        flush=True,
    )


def record_import_contention(package, today, position, n, validate, repetitions=5):
    def manual_write(name):
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute("SET LOCAL lock_timeout = '15s'")
            started = perf_counter()
            imports.lock_catalogs()
            acquired = perf_counter()
            assert Position.objects.filter(pk=position.pk).update(name=name) == 1
        assert Position.objects.get(pk=position.pk).name == name
        return started, round((acquired - started) * 1000, 2)

    baseline, concurrent, preview, overlap = [], [], [], []
    with ThreadPoolExecutor(max_workers=1) as executor:
        for sample in range(repetitions):
            lock_acquired = Event()

            def observe_lock(execute, sql, params, many, context):
                result = execute(sql, params, many, context)
                if sql.startswith("SELECT pg_advisory_xact_lock("):
                    lock_acquired.set()
                return result

            def run_preview():
                try:
                    connection.ensure_connection()
                    started = perf_counter()
                    with connection.execute_wrapper(observe_lock):
                        result = imports.accept(package, today)
                    finished = perf_counter()
                    validate(result)
                    return finished, round((finished - started) * 1000, 2)
                finally:
                    connection.close()
                    lock_acquired.set()

            _, wait = manual_write(f"Ручная должность {sample} — без импорта")
            baseline.append(wait)
            future = executor.submit(run_preview)
            if not lock_acquired.wait(timeout=15):
                raise TimeoutError("Предпросмотр не дошёл до общей блокировки.")
            if future.done():
                future.result()
            started, wait = manual_write(f"Ручная должность {sample} — с импортом")
            finished, duration = future.result(timeout=15)
            concurrent.append(wait)
            preview.append(duration)
            overlap.append(started < finished)

    print(
        json.dumps(
            {
                "scenario": "import_preview_contention",
                "size": n,
                "baseline_lock_ms": baseline,
                "concurrent_lock_ms": concurrent,
                "preview_ms": preview,
                "writer_started_before_preview_return": overlap,
            }
        ),
        flush=True,
    )


def main():
    if (
        os.environ.get("GITHUB_ACTIONS") != "true"
        or os.environ.get("VEQTA_NF_ENV") != "isolated"
        or os.environ.get("DB_PORT") != "55440"
    ):
        raise RuntimeError("Нагрузочная проба допущена только в одноразовом CI.")
    with connection.cursor() as cursor:
        cursor.execute("SELECT current_database(), current_user")
        if cursor.fetchone() != ("veqta_dev", "veqta_dev_runtime"):
            raise RuntimeError("Неверная БД или роль.")

    today = timezone.localdate()
    org = Organization.objects.create(
        name="Синтетическая нагрузка СИЗ", external_id=str(uuid4())
    )
    user = get_user_model().objects.create_user("nf-wear-load")
    user.user_permissions.add(
        *Permission.objects.filter(
            Q(content_type__app_label="workwear")
            | Q(
                content_type__app_label="catalogs",
                content_type__model__in=["employee", "catalogimport", "workwearitem"],
            )
        )
    )
    client = Client()
    client.force_login(user)
    items = WorkwearItem.objects.bulk_create(
        [
            WorkwearItem(
                code=f"WEARLOAD{i}", name=f"СИЗ нагрузка {i}", interval_days=365
            )
            for i in range(12)
        ]
    )
    pos, unit, equipment = uuid4(), uuid4(), uuid4()
    shared = {
        "Positions.csv": [f"{pos};Водитель нагрузочной пробы"],
        "Units.csv": [
            f"{unit};01;Участок нагрузочной пробы;NULL;{org.external_id};{org.name}"
        ],
        "Equipment.csv": [
            f"{equipment};Машина нагрузочной пробы;Самосвал;NULL;NULL;{unit};{org.external_id};{org.name}"
        ],
    }
    directory = [
        f"{uuid4()};LOAD{i:05};Синтетический сотрудник {i:05};Вахта;{pos};{unit};{org.external_id};{org.name}"
        for i in range(10000)
    ]
    manual_position = Position.objects.create(name="Ручная должность нагрузочной пробы")
    for n in (100, 1000, 10000):
        probe_directory(
            n, directory, shared, today, org, user, client, items, manual_position
        )
    for employee_count, item_count in ((100, 1), (800, 4), (1000, 12)):
        probe_batch(employee_count, item_count, org, user, items, client, today)


def probe_directory(n, directory, shared, today, org, user, client, items, position):
    rows = {**shared, "Employees.csv": directory[:n]}
    files = {
        name: (";".join(imports.FILES[name]) + "\n" + "\n".join(lines) + "\n").encode()
        for name, lines in rows.items()
    }

    def check_import(result):
        assert result["employees"]["new"] + result["employees"]["existing"] == n, result

    package = imports.parse_files(files)
    record_import_contention(package, today, position, n, check_import)
    preview = imports.accept(package, today)
    digest = imports.confirmation_digest(package, today, preview)
    record(
        "import",
        n,
        lambda: imports.accept(package, today, apply=True, expected=digest),
        check_import,
    )
    req = WorkwearRequest.objects.create(organization=org, created_by=user)
    endpoint = reverse("workwear:employee_options", args=[req.pk])

    def check_search(response):
        assert response.status_code == 200 and 0 < len(response.json()["results"]) <= 40

    record(
        "remote_search",
        n,
        lambda: client.get(endpoint, {"q": "LOAD00"}),
        check_search,
        7,
    )
    count = min(n, 1000)
    preview_endpoint = reverse("workwear:preview", args=[req.pk])

    def check_preview(response):
        assert response.status_code == 200
        assert f"Однозначно найдено: {count}".encode() in response.content

    record(
        "paste_preview",
        {"directory": n, "selected": count},
        lambda: client.post(
            preview_endpoint,
            {
                "paste": "\n".join(f"LOAD{i:05}" for i in range(count)),
                "items": [items[0].pk],
            },
        ),
        check_preview,
        3,
    )


def probe_batch(employee_count, item_count, org, user, items, client, today):
    req = WorkwearRequest.objects.create(organization=org, created_by=user)
    ids = list(
        Employee.objects.filter(organization=org)
        .order_by("pk")
        .values_list("pk", flat=True)[:employee_count]
    )
    endpoint = reverse("workwear:add", args=[req.pk])
    data = {
        "employee_ids": ",".join(map(str, ids)),
        "items": [item.pk for item in items[:item_count]],
    }
    size = {
        "employees": employee_count,
        "items": item_count,
        "lines": employee_count * item_count,
    }

    def check_add(response):
        assert response.status_code == 302, response.status_code
        assert req.lines.count() == size["lines"]

    record("add", size, lambda: client.post(endpoint, data), check_add)
    record("add_repeat", size, lambda: client.post(endpoint, data), check_add)

    def check_card(response):
        assert response.status_code == 200
        assert (
            f"{employee_count} сотрудников · {size['lines']} позиций".encode()
            in response.content
        )

    card = reverse("workwear:detail", args=[req.pk])
    record("draft_card", size, lambda: client.get(card), check_card, 7)
    record_card_resources(
        "draft_card_resources", size, lambda: client.get(card), check_card
    )

    def check_registration(response):
        assert response.status_code == 302
        req.refresh_from_db()
        assert req.registered

    record(
        "register",
        size,
        lambda: client.post(
            reverse("workwear:register", args=[req.pk]),
            {"request_date": today.isoformat()},
        ),
        check_registration,
    )
    record("registered_card", size, lambda: client.get(card), check_card, 7)
    record_card_resources(
        "registered_card_resources", size, lambda: client.get(card), check_card
    )


main()
