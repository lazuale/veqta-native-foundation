"""Регрессии нативных агрегаций и ссылок пагинации."""

import re
from datetime import timedelta
from html import unescape
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode

from django.db import connection
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from activity.models import Request, RequestStatus, Work, WorkStatus
from catalogs.models import Direction, OperationKind, Organization
from shared.http import page_context

from .test_workflows import actor, route


class ControlAggregationTests(TestCase):
    def test_counts_match_independent_queries(self):
        manager = actor("aggregate-manager", "view_work", "read_control")
        self.client.force_login(manager)
        direction = Direction.objects.create(code="pl", name="ПЛ")
        other_direction = Direction.objects.create(code="other", name="Другое")
        kind = OperationKind.objects.create(code="fix", name="Исправление")
        org = Organization.objects.create(name="АВМ")
        other_org = Organization.objects.create(name="АЛМАЗ")
        empty_org = Organization.objects.create(name="Без работ")
        now = timezone.now()
        today = timezone.localdate(now)
        yesterday = today - timedelta(days=1)
        tomorrow = today + timedelta(days=1)

        def work(**fields):
            row = Work.objects.create(
                **{
                    "direction": direction,
                    "operation_kind": kind,
                    "creator": manager,
                    "assignee": manager,
                    **fields,
                }
            )
            row.organizations.add(org, other_org)
            return row

        overdue = work(due_date=yesterday, next_check_at=now)
        due_today = work(due_date=today)
        work(due_date=tomorrow, assignee=None)
        work(assignee=None, next_check_at=now + timedelta(seconds=1))
        completed = work(status=WorkStatus.COMPLETED, due_date=yesterday)
        work(status=WorkStatus.CANCELLED, due_date=today)
        work(direction=other_direction)

        def request(row, due_date, **fields):
            return Request.objects.create(
                work=row,
                created_by=manager,
                recipient="Бухгалтерия",
                subject="Ответ",
                due_date=due_date,
                **fields,
            )

        request(overdue, yesterday, next_check_at=now)
        request(overdue, tomorrow, next_check_at=now + timedelta(seconds=1))
        request(due_today, today, next_check_at=now - timedelta(seconds=1))
        request(due_today, yesterday, status=RequestStatus.FULFILLED)
        request(due_today, today, status=RequestStatus.CANCELLED)
        # Даже если в синтетических данных остался запрос закрытой работы,
        # он не должен участвовать в управленческом контроле.
        request(completed, yesterday)

        filters = (
            {},
            {"direction": direction.pk},
            {"organization": org.pk},
            {"organization": other_org.pk},
            {"assignee": manager.pk},
            {
                "direction": direction.pk,
                "organization": org.pk,
                "assignee": manager.pk,
            },
            {"organization": empty_org.pk},
        )
        with patch("django.utils.timezone.now", return_value=now):
            for params in filters:
                with self.subTest(params=params):
                    base = Work.objects.filter(
                        **{
                            ("organizations" if key == "organization" else key): value
                            for key, value in params.items()
                        }
                    ).distinct()
                    opened = base.filter(status=WorkStatus.OPEN)
                    pending = Request.objects.filter(
                        status=RequestStatus.PENDING, work__in=opened
                    )
                    # Эталон предыдущей реализации: 12 независимых COUNT.
                    with CaptureQueriesContext(connection) as before:
                        expected = [
                            opened.count(),
                            opened.filter(due_date__lt=today).count(),
                            opened.filter(pk__in=pending.values("work_id")).count(),
                            opened.filter(assignee__isnull=True).count(),
                            opened.filter(due_date=today).count(),
                            opened.filter(next_check_at__lte=now).count(),
                            opened.filter(due_date__isnull=True).count(),
                            base.filter(status=WorkStatus.COMPLETED).count(),
                            pending.count(),
                            pending.filter(due_date__lt=today).count(),
                            pending.filter(due_date=today).count(),
                            pending.filter(next_check_at__lte=now).count(),
                        ]
                    self.assertEqual(len(before), 12)
                    with CaptureQueriesContext(connection) as after:
                        response = self.client.get(route("control"), params)
                    self.assertEqual(response.status_code, 200)
                    actual = [
                        row[1]
                        for section in ("counts", "scopes")
                        for row in response.context[section]
                    ]
                    self.assertEqual(actual, expected)
                    if not params:
                        self.assertEqual(actual, [5, 1, 2, 2, 1, 1, 2, 1, 3, 1, 1, 2])
                    # Пагинация имеет отдельный COUNT, не относящийся к сводке.
                    count_queries = [
                        q["sql"] for q in after if "COUNT(" in q["sql"].upper()
                    ]
                    grouped = [
                        sql for sql in count_queries if "GROUP BY" in sql.upper()
                    ]
                    aggregates = [
                        sql
                        for sql in count_queries
                        if "FILTER (WHERE" in sql.upper() and sql not in grouped
                    ]
                    self.assertEqual(len(aggregates), 2)
                    self.assertEqual(len(grouped), 3)
                    self.assertEqual(len(count_queries), 6)
                    rows = response.context["direction_rows"]
                    self.assertEqual(sum(row["opened"] for row in rows), actual[0])
                    self.assertEqual(sum(row["overdue"] for row in rows), actual[1])
                    self.assertEqual(len(response.context["trend_rows"]), 14)
                    print(
                        f"NF_MEASURE control params={params}: "
                        f"summary COUNT {len(before)} -> {len(aggregates)}, "
                        f"charts {len(grouped)}, including pagination {len(count_queries)}",
                        flush=True,
                    )
            invalid = self.client.get(route("control"), {"assignee": "invalid"})
            self.assertEqual(invalid.status_code, 200)
            self.assertEqual(invalid.context["direction_rows"], [])
            self.assertEqual(invalid.context["trend_rows"], [])
            self.assertEqual(
                [
                    row[1]
                    for section in ("counts", "scopes")
                    for row in invalid.context[section]
                ],
                [0] * 12,
            )


class PaginationQuerystringTests(SimpleTestCase):
    def test_query_parameters_and_htmx_links(self):
        # Повторные и пустые значения не теряются, спецсимволы не меняют URL.
        filters = [
            ("q", 'ПЛ & <АВМ> "50%" + / ?'),
            ("organization", "1"),
            ("organization", "2"),
            ("empty", ""),
        ]
        for number, expected_pages in (
            ("1", ["2", "3", "2"]),
            ("2", ["1", "1", "3", "3"]),
            ("3", ["2", "1", "2"]),
            ("invalid", ["2", "3", "2"]),
            ("999", ["2", "1", "2"]),
        ):
            for target in ("", "#work-results"):
                with self.subTest(number=number, target=target):
                    request = RequestFactory().get(
                        "/works/?"
                        + urlencode(
                            [
                                ("page", "999"),
                                *filters,
                                ("return", "/works/?q=archive"),
                                ("page", number),
                            ]
                        )
                    )
                    html = render_to_string(
                        "components/pagination.html",
                        {
                            **page_context(request, range(75)),
                            "target": target,
                        },
                        request=request,
                    )
                    links = re.findall(r' href="([^"]+)"', html)
                    hx_links = re.findall(r' hx-get="([^"]+)"', html)
                    self.assertEqual(hx_links, links if target else [])
                    self.assertEqual(len(links), len(expected_pages))
                    for link, expected_page in zip(links, expected_pages):
                        self.assertIn("&amp;", link)
                        self.assertEqual(
                            parse_qs(unescape(link)[1:], keep_blank_values=True),
                            {
                                "q": [filters[0][1]],
                                "organization": ["1", "2"],
                                "empty": [""],
                                "page": [expected_page],
                            },
                        )

    def test_no_filters_and_single_page(self):
        request = RequestFactory().get("/works/")
        html = render_to_string(
            "components/pagination.html",
            page_context(request, range(26)),
            request=request,
        )
        self.assertEqual(re.findall(r' href="([^"]+)"', html), ["?page=2"] * 2)
        html = render_to_string(
            "components/pagination.html",
            page_context(request, range(25)),
            request=request,
        )
        self.assertEqual(html.strip(), "")
