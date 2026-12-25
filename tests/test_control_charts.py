"""Данные графиков совпадают с предметными фактами, а не с числом связей."""

from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

from django.test import TestCase
from django.utils import timezone

from activity.models import Work, WorkEntry, WorkKind, WorkStatus
from catalogs.models import Direction, OperationKind, Organization

from .test_workflows import actor, route


class ControlChartsTests(TestCase):
    def test_calendar_boundaries_reopen_and_filters(self):
        manager = actor("charts-manager", "view_work", "read_control")
        self.client.force_login(manager)
        direction = Direction.objects.create(code="pl", name="ПЛ")
        other = Direction.objects.create(code="gsm", name="ГСМ")
        kind = OperationKind.objects.create(
            direction=direction, code="fix", name="Исправление"
        )
        org = Organization.objects.create(name="АВМ")
        second = Organization.objects.create(name="АЛМАЗ")
        zone = ZoneInfo("Europe/Moscow")
        now = datetime(2026, 12, 20, 12, tzinfo=zone)
        today = now.date()
        start = datetime(2026, 12, 7, tzinfo=zone)
        end = datetime(2026, 12, 21, tzinfo=zone)

        def work(created, **fields):
            row = Work.objects.create(
                **{
                    "direction": direction,
                    "operation_kind": kind,
                    "creator": manager,
                    "assignee": manager,
                    **fields,
                }
            )
            Work.objects.filter(pk=row.pk).update(created_at=created)
            return row

        def event(row, recorded, kind=WorkKind.COMPLETED):
            entry = WorkEntry.objects.create(
                work=row, actor=manager, kind=kind, occurred_on=today
            )
            WorkEntry.objects.filter(pk=entry.pk).update(recorded_at=recorded)

        reopened = work(start, due_date=today - timedelta(days=1))
        reopened.organizations.add(org, second)
        event(reopened, start - timedelta(microseconds=1))
        event(reopened, start)
        event(reopened, now, WorkKind.REOPENED)
        event(reopened, end - timedelta(microseconds=1))
        event(reopened, end)
        direct = work(now, status=WorkStatus.COMPLETED)
        direct.organizations.add(org)
        event(direct, now)
        old = work(start - timedelta(microseconds=1), status=WorkStatus.CANCELLED)
        old.organizations.add(org)
        future = work(end, status=WorkStatus.CANCELLED)
        future.organizations.add(org)
        excluded = work(now, direction=other)
        excluded.organizations.add(second)
        event(excluded, now)
        with (
            timezone.override(zone),
            patch("django.utils.timezone.now", return_value=now),
        ):
            response = self.client.get(route("control"), {"organization": org.pk})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(
                response.context["direction_rows"],
                [
                    {
                        "direction_id": direction.pk,
                        "name": "ПЛ",
                        "opened": 1,
                        "overdue": 1,
                    }
                ],
            )
            days = response.context["trend_rows"]
            self.assertEqual(len(days), 14)
            self.assertEqual(days[0]["day"], "2026-12-07")
            self.assertEqual(days[-1]["day"], "2026-12-20")
            self.assertEqual([row["registered"] for row in days], [1] + [0] * 12 + [1])
            self.assertEqual([row["completed"] for row in days], [1] + [0] * 12 + [2])
            self.assertContains(response, 'id="control-trend-data"')
            self.assertContains(response, "Данные по дням")
            self.assertContains(response, "Повторные завершения")

    def test_control_permission(self):
        self.client.force_login(actor("charts-reader", "view_work"))
        self.assertEqual(self.client.get(route("control")).status_code, 403)
