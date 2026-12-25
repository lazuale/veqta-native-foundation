"""Регрессии нативных агрегаций и ссылок пагинации."""

import re
from datetime import date, timedelta
from html import unescape
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode

from django.core.paginator import Paginator
from django.db import connection
from django.db.models import Q
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from activity.models import (
    Request,
    RequestStatus,
    Work,
    WorkDocument,
    WorkEntry,
    WorkKind,
    WorkStatus,
)
from catalogs.models import (
    Department,
    Direction,
    DocumentKind,
    OperationKind,
    Organization,
)
from documents.forms import DocumentFilter
from documents.models import Document
from documents.queries import archive_queryset, document_match, document_match_ids
from shared.http import page_context

from .test_workflows import actor, route


class ControlAggregationTests(TestCase):
    def test_counts_match_independent_queries(self):
        manager = actor("aggregate-manager", "view_work", "read_control")
        self.client.force_login(manager)
        direction = Direction.objects.create(code="pl", name="ПЛ")
        other_direction = Direction.objects.create(code="other", name="Другое")
        kind = OperationKind.objects.create(
            direction=direction, code="fix", name="Исправление"
        )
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
                    self.assertTrue(
                        all("COUNT(DISTINCT" not in sql.upper() for sql in grouped)
                    )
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


class ArchiveQueryTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.reader = actor("archive-query-reader", "view_document")
        cls.direction = Direction.objects.create(
            allows_direct=True, code="archive-query", name="Архив"
        )
        cls.kind = DocumentKind.objects.create(code="archive-memo", name="СЗ")
        cls.org_a = Organization.objects.create(name="Организация А")
        cls.org_b = Organization.objects.create(name="Искомый холдинг")
        cls.site_a = Department.objects.create(name="Участок А")
        cls.site_b = Department.objects.create(name="Искомый участок")

        def doc(name, **fields):
            return Document.objects.create(
                direction=cls.direction,
                document_kind=cls.kind,
                registrar=cls.reader,
                file=f"originals/archive-query-{name}",
                original_name=f"{name}.pdf",
                sha256="0" * 64,
                size_bytes=1,
                **fields,
            )

        cls.first = doc("first", document_date=date(2026, 12, 1))
        cls.first.organizations.add(cls.org_a, cls.org_b)
        cls.first.departments.add(cls.site_a, cls.site_b)
        cls.second = doc(
            "second", document_date=date(2026, 12, 1), number="Искомый номер"
        )
        cls.second.organizations.add(cls.org_a)
        cls.second.departments.add(cls.site_a)
        cls.third = doc("third", document_date=date(2026, 12, 2))
        cls.third.organizations.add(cls.org_b)
        cls.third.departments.add(cls.site_b)
        cls.undated = doc("undated")
        cls.batch = [doc(f"batch-{i:02}", context_note="Пакет") for i in range(27)]
        for row in cls.batch:
            row.organizations.add(cls.org_a, cls.org_b)
            row.departments.add(cls.site_a, cls.site_b)

    def test_cross_link_search_and_unique_ids(self):
        for params, expected in (
            (
                {"q": "Искомый", "organization": self.org_a.pk},
                [*reversed(self.batch), self.second, self.first],
            ),
            (
                {"q": "Искомый", "department": self.site_a.pk},
                [*reversed(self.batch), self.second, self.first],
            ),
            (
                {
                    "q": "Искомый",
                    "organization": self.org_b.pk,
                    "department": self.site_b.pk,
                },
                [*reversed(self.batch), self.third, self.first],
            ),
            ({"q": "Пакет"}, list(reversed(self.batch))),
            ({"number": "Искомый номер"}, [self.second]),
            ({"q": "нет такого совпадения"}, []),
        ):
            with self.subTest(params=params):
                form = DocumentFilter(params)
                self.assertTrue(form.is_valid(), form.errors)
                rows = archive_queryset(form.cleaned_data)
                ids = [row.pk for row in expected]
                self.assertEqual(list(rows.values_list("pk", flat=True)), ids)
                self.assertEqual(rows.count(), len(ids))
                self.assertFalse(rows.query.distinct)

    def test_catalog_search_matches_reference_without_outer_joins(self):
        operation = OperationKind.objects.create(
            direction=self.direction, code="archive-literal", name="Метка%_"
        )
        self.first.operation_kind = operation
        self.first.save(update_fields=["operation_kind"])
        for term in ("Архив", "СЗ", "Метка%_", "Искомый", "Пакет", "нет совпадений"):
            with self.subTest(term=term):
                # Independent reference includes both many-to-many collections.
                expected = set(
                    Document.objects.filter(
                        Q(number__icontains=term)
                        | Q(original_name__icontains=term)
                        | Q(context_note__icontains=term)
                        | Q(direction__name__icontains=term)
                        | Q(operation_kind__name__icontains=term)
                        | Q(document_kind__name__icontains=term)
                        | Q(organizations__name__icontains=term)
                        | Q(departments__name__icontains=term)
                    ).values_list("pk", flat=True)
                )
                qs = Document.objects.filter(document_match(term))
                with CaptureQueriesContext(connection) as queries:
                    self.assertEqual(qs.count(), len(expected))
                self.assertEqual(len(queries), 1)
                for table in (
                    "catalogs_direction",
                    "catalogs_operationkind",
                    "catalogs_documentkind",
                ):
                    self.assertNotIn(f'JOIN "{table}"', queries[0]["sql"])
                self.assertEqual(set(qs.values_list("pk", flat=True)), expected)
                self.assertEqual(
                    set(document_match_ids(term).values_list("pk", flat=True)), expected
                )

    def test_null_dates_and_stable_order(self):
        dated = [self.third, self.second, self.first]
        undated = [*reversed(self.batch), self.undated]
        all_rows = [self.first, self.second, self.third, self.undated, *self.batch]
        for sort, expected in (
            ("", list(reversed(all_rows))),
            ("old", all_rows),
            ("date_asc", [self.second, self.first, self.third, *undated]),
            ("date_desc", [*dated, *undated]),
        ):
            with self.subTest(sort=sort):
                form = DocumentFilter({"sort": sort})
                self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(
                    list(
                        archive_queryset(form.cleaned_data).values_list("pk", flat=True)
                    ),
                    [row.pk for row in expected],
                )

    def test_real_archive_pagination_and_access(self):
        self.client.force_login(self.reader)
        for headers in (
            {},
            {"HX-Request": "true"},
            {"HX-Request": "true", "HX-History-Restore-Request": "true"},
        ):
            for number, expected_number, expected in (
                ("invalid", 1, list(reversed(self.batch))[:25]),
                ("999", 2, list(reversed(self.batch))[25:]),
            ):
                with self.subTest(headers=headers, number=number):
                    response = self.client.get(
                        route("document_list"),
                        {"q": "Пакет", "page": number},
                        headers=headers,
                    )
                    self.assertEqual(response.status_code, 200)
                    page = response.context["page"]
                    self.assertEqual(page.paginator.count, 27)
                    self.assertEqual(page.paginator.num_pages, 2)
                    self.assertEqual(page.number, expected_number)
                    self.assertEqual(
                        [row.pk for row in page.object_list],
                        [row.pk for row in expected],
                    )
        response = self.client.get(route("document_list"), {"organization": "invalid"})
        self.assertEqual(response.context["page"].paginator.count, 0)
        self.assertFalse(response.context["form"].is_valid())
        self.client.logout()
        self.assertEqual(self.client.get(route("document_list")).status_code, 302)
        self.client.force_login(actor("archive-query-denied", "view_work"))
        self.assertEqual(self.client.get(route("document_list")).status_code, 403)


class WorkRegistrySearchTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.reader = actor("work-query-reader", "view_work", "view_document")
        cls.restricted = actor("work-query-restricted", "view_work")
        direction = Direction.objects.create(code="work-query", name="Работы")
        operation = OperationKind.objects.create(
            direction=direction, code="work-query", name="Проверка"
        )
        kind = DocumentKind.objects.create(code="work-query", name="Основание")
        cls.org_a = Organization.objects.create(name="Организация А")
        org_b = Organization.objects.create(name="work-query-token organization")
        cls.site_a = Department.objects.create(name="Участок А")
        site_b = Department.objects.create(name="work-query-token site")
        document = Document.objects.create(
            direction=direction,
            operation_kind=operation,
            document_kind=kind,
            registrar=cls.reader,
            file="originals/work-query",
            original_name="original.pdf",
            sha256="0" * 64,
            size_bytes=1,
        )
        document.organizations.add(
            Organization.objects.create(name="doc-query-token organization")
        )
        document.departments.add(Department.objects.create(name="doc-query-token site"))

        cls.rows = []
        for i in range(27):
            row = Work.objects.create(
                direction=direction,
                operation_kind=operation,
                creator=cls.reader,
                description="doc-query-token" if i == 0 else "",
            )
            row.organizations.add(cls.org_a, org_b)
            row.departments.add(cls.site_a, site_b)
            for purpose in ("basis", "material"):
                WorkDocument.objects.create(
                    work=row, document=document, purpose=purpose
                )
            entry = WorkEntry.objects.create(
                work=row,
                actor=cls.reader,
                kind=WorkKind.NOTE,
                text="doc-query-token" if i == 0 else "",
            )
            entry.documents.add(document)
            cls.rows.append(row)
        Work.objects.filter(pk__in=[row.pk for row in cls.rows]).update(
            created_at=timezone.now()
        )

    def test_paginated_search_preserves_count_flags_and_acl(self):
        for user, expected, document_access in (
            (self.reader, self.rows, True),
            (self.restricted, self.rows[:1], False),
        ):
            self.client.force_login(user)
            for number in ("1", "999"):
                for headers in (
                    {},
                    {"HX-Request": "true"},
                    {"HX-Request": "true", "HX-History-Restore-Request": "true"},
                ):
                    with self.subTest(user=user, number=number, headers=headers):
                        response = self.client.get(
                            route("work_list"),
                            {
                                "scope": "all",
                                "q": "doc-query-token",
                                "sort": "old",
                                "page": number,
                            },
                            headers=headers,
                        )
                        self.assertEqual(response.status_code, 200)
                        page = response.context["page"]
                        self.assertIs(type(page.paginator), Paginator)
                        self.assertEqual(page.paginator.count, len(expected))
                        self.assertEqual(
                            page.paginator.num_pages, (len(expected) + 24) // 25
                        )
                        start = 25 if len(expected) > 25 and number == "999" else 0
                        self.assertEqual(page.number, start // 25 + 1)
                        self.assertEqual(
                            [work.pk for work in page.object_list],
                            [work.pk for work in expected[start : start + 25]],
                        )
                        for row in page.object_list:
                            direct = row.pk == self.rows[0].pk
                            self.assertEqual(row.direct_match, direct)
                            self.assertEqual(row.history_match, direct)
                            self.assertEqual(
                                getattr(row, "document_match", False),
                                document_access,
                            )

    def test_direct_and_no_search_count_with_relational_filters(self):
        self.client.force_login(self.reader)
        for params in ({"q": "work-query-token"}, {}):
            response = self.client.get(
                route("work_list"),
                {
                    "scope": "all",
                    "organization": self.org_a.pk,
                    "department": self.site_a.pk,
                    "sort": "recent",
                    "page": "999",
                    **params,
                },
            )
            page = response.context["page"]
            self.assertIs(type(page.paginator), Paginator)
            self.assertEqual(page.paginator.count, 27)
            self.assertEqual(page.number, 2)
            self.assertEqual(
                [work.pk for work in page.object_list],
                [work.pk for work in reversed(self.rows[:2])],
            )
            if params:
                for row in page.object_list:
                    self.assertTrue(row.direct_match)
                    self.assertFalse(row.history_match)
                    self.assertFalse(row.document_match)
        invalid = self.client.get(route("work_list"), {"organization": "invalid"})
        self.assertEqual(invalid.context["page"].paginator.count, 0)
