"""Адресная коррекция зарегистрированных фактов, без inline всей заявки."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.db import close_old_connections, connection, connections
from django.test import Client, TestCase, TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from workwear import services
from workwear.models import WorkwearLine, WorkwearRequest

from .test_workwear import fixtures


def admin_url(action, obj=None):
    return reverse(
        f"admin:workwear_workwearline_{action}", args=[obj.pk] if obj else []
    )


class WorkwearAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        (
            cls.org,
            cls.other,
            cls.employee,
            cls.second,
            cls.outsider,
            cls.item,
            cls.suit,
            cls.user,
            cls.req,
        ) = fixtures()
        services.add_lines(cls.req.pk, [cls.employee.pk], [cls.item.pk, cls.suit.pk])
        services.register(cls.req.pk, cls.user, timezone.localdate())
        cls.line = cls.req.lines.get(item=cls.item)
        cls.draft = WorkwearRequest.objects.create(
            organization=cls.org, created_by=cls.user
        )
        services.add_lines(cls.draft.pk, [cls.employee.pk], [cls.item.pk])
        cls.admin = get_user_model().objects.create_superuser(
            "correction-admin", password="synthetic-only"
        )

    def setUp(self):
        self.client.force_login(self.admin)

    def test_read_only_admin_forms_do_not_create_savepoints(self):
        for endpoint in (
            reverse("admin:workwear_workwearrequest_change", args=[self.req.pk]),
            admin_url("add"),
            admin_url("change", self.line),
            admin_url("delete", self.line),
        ):
            with (
                self.subTest(endpoint=endpoint),
                CaptureQueriesContext(connection) as queries,
            ):
                self.assertEqual(self.client.get(endpoint).status_code, 200)
            self.assertFalse(
                any("SAVEPOINT" in query["sql"] for query in queries.captured_queries)
            )

    def test_add_and_duplicate_and_foreign_draft(self):
        endpoint = admin_url("add")
        data = {
            "request": self.req.pk,
            "employee": self.second.pk,
            "item": self.item.pk,
            "_save": "1",
        }
        self.assertEqual(
            self.client.get(endpoint, {"request": self.req.pk}).status_code, 200
        )
        self.assertEqual(self.client.post(endpoint, data).status_code, 302)
        self.assertEqual(self.req.lines.count(), 3)
        new = self.req.lines.get(employee=self.second, item=self.item)
        self.assertTrue(
            LogEntry.objects.filter(
                content_type__model="workwearline", object_id=str(new.pk), action_flag=1
            ).exists()
        )
        self.assertContains(self.client.post(endpoint, data), "уже есть в заявке")
        self.assertContains(
            self.client.post(endpoint, {**data, "employee": self.outsider.pk}),
            "Сотрудник должен принадлежать",
        )
        for invalid in (self.draft.pk, "bad", ""):
            response = self.client.post(endpoint, {**data, "request": invalid})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.context["adminform"].form.errors)
        self.assertEqual(self.req.lines.count(), 3)
        self.assertEqual(self.draft.lines.count(), 1)

    def test_edit_duplicate_no_reparent_or_bulk_delete(self):
        endpoint = admin_url("change", self.line)
        data = {
            "request": self.draft.pk,
            "employee": self.employee.pk,
            "item": self.suit.pk,
            "_save": "1",
        }
        self.assertContains(self.client.post(endpoint, data), "уже есть в заявке")
        self.assertEqual(
            self.client.post(
                endpoint, {**data, "employee": self.second.pk}
            ).status_code,
            302,
        )
        self.line.refresh_from_db()
        self.assertEqual(self.line.request_id, self.req.pk)
        self.assertEqual(self.line.employee_id, self.second.pk)
        self.assertEqual(self.req.lines.count(), 2)
        list_url = admin_url("changelist")
        self.assertNotContains(self.client.get(list_url), 'value="delete_selected"')
        self.client.post(
            list_url,
            {
                "action": "delete_selected",
                "_selected_action": list(self.req.lines.values_list("pk", flat=True)),
                "post": "yes",
            },
        )
        self.assertEqual(self.req.lines.count(), 2)
        draft_line = self.draft.lines.get()
        for action in ("change", "delete"):
            self.assertEqual(
                self.client.get(admin_url(action, draft_line)).status_code, 302
            )
        self.assertTrue(self.draft.lines.filter(pk=draft_line.pk).exists())

    def test_request_only_admin_cannot_correct_lines_or_draft(self):
        staff = get_user_model().objects.create_user("request-admin", is_staff=True)
        staff.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="workwear", codename="change_workwearrequest"
            )
        )
        self.client.force_login(staff)
        endpoint = reverse("admin:workwear_workwearrequest_change", args=[self.req.pk])
        self.assertNotContains(self.client.get(endpoint), "Открыть строки заявки")
        self.assertEqual(self.client.post(admin_url("add"), {}).status_code, 403)
        draft = reverse("admin:workwear_workwearrequest_change", args=[self.draft.pk])
        self.assertEqual(
            self.client.post(
                draft, {"request_date": timezone.localdate().isoformat(), "_save": "1"}
            ).status_code,
            403,
        )
        self.draft.refresh_from_db()
        self.assertFalse(self.draft.registered)

    def test_parent_and_line_permissions(self):
        staff = get_user_model().objects.create_user("correction-staff", is_staff=True)
        self.client.force_login(staff)
        line_perms = Permission.objects.filter(
            content_type__app_label="workwear", content_type__model="workwearline"
        )
        staff.user_permissions.add(*line_perms)
        self.assertEqual(self.client.get(admin_url("changelist")).status_code, 403)
        self.assertEqual(self.client.get(admin_url("add")).status_code, 403)
        self.assertEqual(
            self.client.post(
                admin_url("change", self.line),
                {"employee": self.second.pk, "item": self.item.pk},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                admin_url("delete", self.line), {"post": "yes"}
            ).status_code,
            403,
        )
        staff.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="workwear", codename="view_workwearrequest"
            )
        )
        self.assertEqual(self.client.get(admin_url("changelist")).status_code, 200)
        self.assertEqual(
            self.client.post(
                admin_url("change", self.line),
                {"employee": self.second.pk, "item": self.item.pk},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                admin_url("delete", self.line), {"post": "yes"}
            ).status_code,
            403,
        )
        staff.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="workwear", codename="change_workwearrequest"
            )
        )
        self.assertEqual(
            self.client.post(
                admin_url("change", self.line),
                {"employee": self.second.pk, "item": self.item.pk, "_save": "1"},
            ).status_code,
            302,
        )
        staff.user_permissions.remove(
            Permission.objects.get(
                content_type__app_label="workwear", codename="delete_workwearline"
            )
        )
        self.assertEqual(
            self.client.post(
                admin_url("delete", self.line), {"post": "yes"}
            ).status_code,
            403,
        )
        self.assertEqual(self.req.lines.count(), 2)


class WorkwearAdminRaces(TransactionTestCase):
    def test_two_deletions_cannot_empty_registered_request(self):
        _org, _other, employee, _second, _outsider, item, suit, user, req = fixtures()
        services.add_lines(req.pk, [employee.pk], [item.pk, suit.pk])
        services.register(req.pk, user, timezone.localdate())
        admin = get_user_model().objects.create_superuser(
            "race-correction-admin", password="synthetic-only"
        )
        lines = list(req.lines.all())
        barrier = Barrier(2)

        def delete(line):
            close_old_connections()
            try:
                client = Client()
                client.force_login(admin)
                barrier.wait(timeout=10)
                return client.post(
                    admin_url("delete", line), {"post": "yes"}
                ).status_code
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(list(pool.map(delete, lines)), [302, 302])
        self.assertEqual(WorkwearLine.objects.filter(request=req).count(), 1)
        self.assertEqual(
            LogEntry.objects.filter(
                content_type__model="workwearline", action_flag=3
            ).count(),
            1,
        )
