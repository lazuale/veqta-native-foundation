from django.db.models import Q

"""Проверки предметного расширения на синтетических данных PostgreSQL CI."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

from django.contrib.admin.models import LogEntry
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.db import IntegrityError, close_old_connections, connections, transaction
from django.test import Client, TestCase, TransactionTestCase
from django.urls import reverse
from django.utils import timezone

from catalogs.models import (
    CatalogImport,
    Department,
    Employee,
    Organization,
    Position,
    WorkwearItem,
)
from workwear import queries, services
from workwear.models import WorkwearLine, WorkwearRequest


def fixtures():
    org = Organization.objects.create(name="Тест А", external_id="test-a")
    other = Organization.objects.create(name="Тест Б", external_id="test-b")
    latest = CatalogImport.objects.create(
        source_date=timezone.localdate(), employee_count=3
    )
    department = Department.objects.create(name="Участок")
    driver = Position.objects.create(name="Водитель")
    mechanic = Position.objects.create(name="Машинист")
    employee = Employee.objects.create(
        organization=org,
        employee_guid=uuid4(),
        personnel_number="001",
        full_name="Тестовое ФИО",
        position=driver,
        department=department,
        last_seen_import=latest,
    )
    second = Employee.objects.create(
        organization=org,
        employee_guid=uuid4(),
        personnel_number="002",
        full_name="Тестовое ФИО",
        position=mechanic,
        department=department,
        last_seen_import=latest,
    )
    outsider = Employee.objects.create(
        organization=other,
        employee_guid=uuid4(),
        personnel_number="003",
        full_name="Другой",
        last_seen_import=latest,
    )
    item = WorkwearItem.objects.create(code="HELMET", name="Каска", interval_days=365)
    suit = WorkwearItem.objects.create(code="SUIT", name="Костюм", interval_days=180)
    user = get_user_model().objects.create_user("workwear-user")
    user.user_permissions.add(
        *Permission.objects.filter(
            Q(content_type__app_label="workwear")
            | Q(
                content_type__app_label="catalogs",
                content_type__model__in=["employee", "catalogimport", "workwearitem"],
            )
        )
    )
    req = WorkwearRequest.objects.create(organization=org, created_by=user)
    return org, other, employee, second, outsider, item, suit, user, req


def url(name, pk=None):
    return reverse("workwear:" + name, args=[] if pk is None else [pk])


class WorkwearTests(TestCase):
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
        cls.reader = get_user_model().objects.create_user("reader")
        cls.reader.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="workwear", codename="view_workwearrequest"
            )
        )
        cls.admin = get_user_model().objects.create_superuser(
            "admin-wear", password="synthetic-only"
        )

    def setUp(self):
        self.client.force_login(self.user)

    def add(self, req=None, people=None, items=None):
        return services.add_lines(
            (req or self.req).pk,
            people or [self.employee.pk],
            items or [self.item.pk],
        )

    def test_card_http_variants(self):
        endpoint = url("detail", self.req.pk)
        fragment = self.client.get(endpoint, headers={"HX-Request": "true"})
        self.assertTemplateUsed(fragment, "workwear/card.html")
        self.assertTemplateNotUsed(fragment, "workwear/detail.html")
        restored = self.client.get(
            endpoint,
            headers={"HX-Request": "true", "HX-History-Restore-Request": "true"},
        )
        self.assertTemplateUsed(restored, "workwear/detail.html")
        for response in (fragment, restored):
            self.assertIn("HX-Request", response["Vary"])
            self.assertIn("HX-History-Restore-Request", response["Vary"])

    def test_create_and_registry(self):
        self.assertRedirects(self.client.get(reverse("home")), url("registry"))
        self.assertEqual(self.client.get(url("registry")).status_code, 200)
        self.assertEqual(self.client.get(url("create")).status_code, 200)
        response = self.client.post(url("create"), {"organization": self.org.pk})
        self.assertEqual(response.status_code, 302)
        created = WorkwearRequest.objects.latest("pk")
        self.assertEqual(created.created_by, self.user)
        self.assertFalse(created.registered)
        self.assertEqual(created.lines.count(), 0)
        self.assertContains(self.client.get(response.url), "Добавить сотрудников")

    def test_cartesian_and_idempotent(self):
        people = [self.employee.pk, self.second.pk, self.employee.pk]
        items = [self.item.pk, self.suit.pk]
        self.assertEqual(self.add(people=people, items=items), 4)
        self.assertEqual(self.add(people=people, items=items), 0)
        self.assertEqual(self.req.lines.count(), 4)
        self.assertEqual(
            services.remove_lines(self.req.pk, [self.employee.pk], [self.item.pk]), 1
        )
        self.assertEqual(self.req.lines.count(), 3)
        self.assertContains(self.client.get(url("detail", self.req.pk)), "Тестовое ФИО")

    def test_mass_preview_resolves_only_unique(self):
        response = self.client.post(
            url("preview", self.req.pk),
            {
                "paste": "001\nТестовое ФИО\n001\nНЕИЗВЕСТНЫЙ",
                "items": [self.item.pk],
            },
        )
        self.assertContains(response, "Однозначно найдено: 1")
        self.assertContains(response, "Уточнить совпадения: 1")
        self.assertContains(response, "Не найдено: 1")
        self.assertEqual(self.req.lines.count(), 0)
        response = self.client.post(
            url("add", self.req.pk),
            {
                "employee_ids": str(self.employee.pk),
                "resolved_ids": str(self.second.pk),
                "items": [self.item.pk],
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.req.lines.count(), 2)

    def test_ambiguous_choice_recalculates_preview_without_writes(self):
        endpoint = url("preview", self.req.pk)
        data = {"paste": "Тестовое ФИО", "items": [self.item.pk]}
        initial = self.client.post(endpoint, data)
        self.assertContains(initial, "Уточнить совпадения: 1")
        self.assertContains(initial, 'type="submit" disabled')
        result = self.client.post(
            endpoint, {**data, "resolved_ids": str(self.second.pk)}
        )
        self.assertEqual(result.context["selected_count"], 1)
        self.assertEqual(result.context["new_count"], 1)
        self.assertFalse(result.context["ambiguous"])
        self.assertFalse(self.req.lines.exists())
        invalid = self.client.post(
            endpoint, {**data, "resolved_ids": str(self.outsider.pk)}
        )
        self.assertEqual(invalid.context["selected_count"], 0)
        self.assertTrue(invalid.context["ambiguous"])

    def test_count_people_before_choosing_items(self):
        result = self.client.post(url("preview", self.req.pk), {"paste": "001"})
        self.assertEqual(result.context["selected_count"], 1)
        self.assertEqual(result.context["new_count"], 0)
        self.assertContains(result, "Выберите позиции СИЗ")
        self.assertContains(result, 'type="submit" disabled')
        self.assertFalse(self.req.lines.exists())

    def test_inline_preview_distinguishes_existing_and_historical_pairs(self):
        historical = WorkwearRequest.objects.create(
            organization=self.org, created_by=self.user
        )
        self.add(req=historical, items=[self.suit.pk])
        services.register(
            historical.pk, self.user, timezone.localdate() - timedelta(days=1)
        )
        self.add()
        headers = {"HX-Request": "true"}
        data = {
            "paste": "001\n002\n001",
            "items": [self.item.pk, self.suit.pk],
        }
        response = self.client.post(url("preview", self.req.pk), data, headers=headers)
        self.assertTemplateUsed(response, "workwear/preview_result.html")
        self.assertTemplateNotUsed(response, "workwear/selection_page.html")
        self.assertEqual(response.context["existing_count"], 1)
        self.assertEqual(response.context["new_count"], 3)
        self.assertEqual(response.context["repeat_count"], 1)
        self.assertEqual(response.context["duplicate_inputs"], 1)
        self.assertContains(response, "Уже в заявке")
        self.assertContains(response, "ещё 179 дн.")
        self.assertEqual(self.req.lines.count(), 1)
        result = self.client.post(
            url("add", self.req.pk),
            {
                "employee_ids": f"{self.employee.pk},{self.second.pk}",
                "items": [self.item.pk, self.suit.pk],
            },
            follow=True,
        )
        self.assertRedirects(result, url("detail", self.req.pk))
        self.assertContains(result, "Добавлено строк: 3.")
        self.assertEqual(self.req.lines.count(), 4)
        response = self.client.post(url("preview", self.req.pk), data, headers=headers)
        self.assertEqual(response.context["new_count"], 0)
        self.assertEqual(response.context["existing_count"], 4)
        self.assertEqual(response.context["repeat_count"], 0)
        self.assertContains(response, 'type="submit" disabled')

    def test_inline_preview_rejects_invalid_and_registered_requests(self):
        headers = {"HX-Request": "true"}
        response = self.client.post(url("preview", self.req.pk), {}, headers=headers)
        self.assertTemplateUsed(response, "workwear/preview_result.html")
        self.assertContains(response, 'role="alert"')
        self.assertFalse(self.req.lines.exists())
        self.add()
        services.register(self.req.pk, self.user, timezone.localdate())
        response = self.client.post(url("preview", self.req.pk), {}, headers=headers)
        self.assertContains(response, "Заявка уже зарегистрирована")
        self.assertTemplateNotUsed(response, "workwear/card.html")
        self.assertEqual(self.req.lines.count(), 1)

    def test_group_selection(self):
        response = self.client.post(
            url("preview", self.req.pk),
            {
                "group": "on",
                "position": str(self.employee.position_id),
                "department": str(self.employee.department_id),
                "items": [self.item.pk],
            },
        )
        self.assertContains(response, "Однозначно найдено: 1")
        self.assertNotContains(response, "Другой")
        response = self.client.post(
            url("preview", self.req.pk), {"group": "on", "items": [self.item.pk]}
        )
        self.assertContains(response, "Однозначно найдено: 2")

    def test_group_department_tree_and_organization_boundary(self):
        root = Department.objects.create(name="Головное подразделение")
        branch = Department.objects.create(name="Филиал", parent=root)
        leaf = Department.objects.create(name="Цех", parent=branch)
        other_branch = Department.objects.create(name="Чужой филиал", parent=root)
        unused = Department.objects.create(name="Без сотрудников", parent=root)
        Employee.objects.filter(pk=self.employee.pk).update(department=leaf)
        Employee.objects.filter(pk=self.second.pk).update(department=branch)
        Employee.objects.filter(pk=self.outsider.pk).update(department=other_branch)
        inactive = Employee.objects.create(
            organization=self.org,
            personnel_number="004",
            full_name="Неактивный",
            department=unused,
            is_active=False,
        )
        endpoint = url("preview", self.req.pk)
        form = self.client.get(endpoint).context["selection"]
        self.assertEqual(
            {value for value, _ in form.fields["department"].choices},
            {"", str(root.pk), str(branch.pk), str(leaf.pk)},
        )
        for department, position, expected in (
            (root, "", {self.employee.pk, self.second.pk}),
            (branch, "", {self.employee.pk, self.second.pk}),
            (leaf, "", {self.employee.pk}),
            (root, self.employee.position_id, {self.employee.pk}),
        ):
            response = self.client.post(
                endpoint,
                {
                    "group": "on",
                    "department": department.pk,
                    "position": position,
                    "items": [self.item.pk],
                },
            )
            self.assertFalse(response.context["selection"].errors)
            self.assertEqual(response.context["selected_count"], len(expected))
            self.assertEqual(
                set(
                    map(int, response.context["add"].initial["employee_ids"].split(","))
                ),
                expected,
            )
        for department in (other_branch, inactive.department):
            response = self.client.post(
                endpoint, {"group": "on", "department": department.pk}
            )
            self.assertIn("department", response.context["selection"].errors)
        self.assertFalse(self.req.lines.exists())

    def test_search_by_cyrillic_name_parts_in_any_order(self):
        Employee.objects.filter(pk=self.employee.pk).update(
            full_name="Петров  Пётр Петрович"
        )
        Employee.objects.filter(pk=self.outsider.pk).update(
            full_name="Петров Пётр Петрович"
        )
        endpoint = url("employee_options", self.req.pk)
        for query in ("ПЕТР", "петров   ПЁТР", "петрович пётр", "001"):
            with self.subTest(query=query):
                rows = self.client.get(endpoint, {"q": query}).json()["results"]
                self.assertEqual(
                    [row["value"] for row in rows], [str(self.employee.pk)]
                )
        self.assertEqual(
            self.client.get(endpoint, {"q": "несуществующий"}).json()["results"],
            [],
        )

    def test_search_is_scoped(self):
        result = self.client.get(
            url("employee_options", self.req.pk), {"q": "00"}
        ).json()["results"]
        self.assertEqual(
            {row["value"] for row in result},
            {str(self.employee.pk), str(self.second.pk)},
        )
        self.assertEqual(
            self.client.get(url("employee_options", self.req.pk), {"q": "0"}).json(),
            {"results": []},
        )

    def test_outsider_or_inactive_item_rejected_atomically(self):
        with self.assertRaises(ValidationError):
            self.add(people=[self.employee.pk, self.outsider.pk])
        self.assertFalse(self.req.lines.exists())
        self.suit.is_active = False
        self.suit.save(update_fields=["is_active"])
        with self.assertRaises(ValidationError):
            self.add(items=[self.item.pk, self.suit.pk])
        self.assertFalse(self.req.lines.exists())

    def test_new_import_does_not_remove_previous_composition(self):
        self.add()
        CatalogImport.objects.create(source_date=timezone.localdate(), employee_count=1)
        self.add(people=[self.second.pk])
        self.assertEqual(self.req.lines.count(), 2)
        services.register(self.req.pk, self.user, timezone.localdate())
        self.req.refresh_from_db()
        self.assertTrue(self.req.registered)

    def test_registration_constraints_and_immutability(self):
        with self.assertRaises(ValidationError):
            services.register(self.req.pk, self.user, timezone.localdate())
        self.add()
        when = timezone.localdate()
        with self.assertRaises(ValidationError):
            services.register(self.req.pk, self.user, when + timedelta(days=1))
        self.assertEqual(
            self.client.post(
                url("register", self.req.pk), {"request_date": when.isoformat()}
            ).status_code,
            302,
        )
        self.req.refresh_from_db()
        self.assertEqual(self.req.request_date, when)
        self.assertEqual(self.req.registered_by, self.user)
        for action in (
            lambda: self.add(),
            lambda: services.remove_lines(
                self.req.pk, [], [], all_employees=True, all_items=True
            ),
            lambda: services.delete_draft(self.req.pk),
            lambda: services.register(self.req.pk, self.user, when),
        ):
            with self.assertRaises(ValidationError):
                action()
        self.assertNotContains(
            self.client.get(url("detail", self.req.pk)), "Добавить сотрудников"
        )

    def test_registered_only_for_repeat_warning(self):
        now = timezone.localdate()
        earlier = WorkwearRequest.objects.create(
            organization=self.org, created_by=self.user
        )
        self.add(earlier)
        self.add()
        self.assertEqual(
            queries.repeat_dates(self.req, [self.employee.pk], [self.item.pk]), {}
        )
        services.register(earlier.pk, self.user, now - timedelta(days=120))
        assert queries.repeat_dates(self.req, [self.employee.pk], [self.item.pk])[
            (self.employee.pk, self.item.pk)
        ] == now - timedelta(days=120)
        response = self.client.get(url("detail", self.req.pk), {"repeat": "1"})
        self.assertContains(response, "ещё 245 дн.")
        self.assertEqual(response.context["repeat_count"], 1)
        history = self.client.get(url("employee_history", self.employee.pk))
        self.assertEqual(history.context["page"].paginator.count, 1)
        self.assertEqual(
            history.context["page"][0].control_date, now + timedelta(days=245)
        )
        self.assertEqual(
            self.client.get(url("employee_history", self.second.pk))
            .context["page"]
            .paginator.count,
            0,
        )
        # На границе интервала предупреждение исчезает, в историю запись всё равно входит.
        earlier.request_date = now - timedelta(days=365)
        earlier.save(update_fields=["request_date"])
        self.assertEqual(
            self.client.get(url("detail", self.req.pk), {"repeat": "1"}).context[
                "repeat_count"
            ],
            0,
        )

    def test_same_day_prior_registered_and_self_excluded(self):
        day = timezone.localdate()
        self.add()
        services.register(self.req.pk, self.user, day)
        self.req.refresh_from_db()
        next_req = WorkwearRequest.objects.create(
            organization=self.org, created_by=self.user
        )
        self.add(next_req)
        services.register(next_req.pk, self.user, day)
        next_req.refresh_from_db()
        self.assertEqual(
            queries.repeat_dates(self.req, [self.employee.pk], [self.item.pk]), {}
        )
        self.assertEqual(
            queries.repeat_dates(next_req, [self.employee.pk], [self.item.pk])[
                (self.employee.pk, self.item.pk)
            ],
            day,
        )

    def test_native_card_selection_prepares_assignment_without_writes(self):
        people = [self.employee.pk, self.second.pk]
        self.add(people=people)
        response = self.client.post(
            url("preview", self.req.pk),
            {"select_existing": "1", "selected_employees": people, "all_items": "on"},
        )
        self.assertTemplateUsed(response, "workwear/selection_page.html")
        self.assertCountEqual(
            [person.pk for person in response.context["selected_objects"]], people
        )
        self.assertEqual(self.req.lines.count(), 2)

    def test_native_card_selection_removes_only_checked_employees(self):
        self.add(people=[self.employee.pk, self.second.pk])
        response = self.client.post(
            url("remove", self.req.pk),
            {"selected_employees": [self.employee.pk], "all_items": "on"},
        )
        self.assertRedirects(response, url("detail", self.req.pk))
        self.assertEqual(
            list(self.req.lines.values_list("employee_id", flat=True)), [self.second.pk]
        )

    def test_remove_all_and_htmx_fragment(self):
        self.add(
            people=[self.employee.pk, self.second.pk],
            items=[self.item.pk, self.suit.pk],
        )
        response = self.client.post(
            url("remove", self.req.pk),
            {
                "all_employees": "on",
                "items": [self.item.pk],
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertContains(response, "Удалено строк: 2")
        self.assertTemplateUsed(response, "workwear/card.html")
        self.assertEqual(self.req.lines.count(), 2)
        self.assertEqual(self.client.post(url("delete", self.req.pk)).status_code, 302)
        self.assertFalse(WorkwearRequest.objects.filter(pk=self.req.pk).exists())

    def test_permission_and_method_boundaries(self):
        self.client.force_login(self.reader)
        self.assertEqual(self.client.get(url("detail", self.req.pk)).status_code, 200)
        self.assertEqual(
            self.client.get(
                url("employee_options", self.req.pk), {"q": "00"}
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(url("employee_history", self.employee.pk)).status_code, 403
        )
        for action in ("preview", "add", "remove", "register", "delete"):
            self.assertEqual(
                self.client.post(url(action, self.req.pk), {}).status_code, 403
            )
        self.assertEqual(self.client.get(url("create")).status_code, 403)
        self.client.logout()
        self.assertEqual(self.client.get(url("registry")).status_code, 302)
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(url("delete", self.req.pk)).status_code, 405)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.user)
        self.assertEqual(csrf.post(url("delete", self.req.pk)).status_code, 403)

    def test_malformed_selection_and_empty_register(self):
        self.assertContains(
            self.client.post(url("preview", self.req.pk), {"items": [self.item.pk]}),
            "Выберите сотрудников",
        )
        self.assertContains(
            self.client.post(
                url("add", self.req.pk), {"employee_ids": "x", "items": [self.item.pk]}
            ),
            "Некорректный выбор",
        )
        self.assertContains(
            self.client.post(
                url("register", self.req.pk),
                {"request_date": timezone.localdate().isoformat()},
            ),
            "Нельзя зарегистрировать пустую",
        )

    def test_unique_and_check_physical(self):
        self.add()
        for action in (
            lambda: WorkwearLine.objects.create(
                request=self.req, employee=self.employee, item=self.item
            ),
            lambda: WorkwearItem.objects.create(
                code="BAD", name="Ошибка", interval_days=0
            ),
            lambda: WorkwearRequest.objects.filter(pk=self.req.pk).update(
                request_date=timezone.localdate()
            ),
        ):
            with self.assertRaises(IntegrityError), transaction.atomic():
                action()

    def test_admin_corrects_and_preserves_nonempty(self):
        self.add()
        services.register(self.req.pk, self.user, timezone.localdate())
        line = self.req.lines.get()
        self.client.force_login(self.admin)
        endpoint = reverse("admin:workwear_workwearrequest_change", args=[self.req.pk])
        self.assertEqual(self.client.get(endpoint).status_code, 200)
        date = timezone.localdate() - timedelta(days=1)
        self.assertEqual(
            self.client.post(
                endpoint, {"request_date": date.isoformat(), "_save": "1"}
            ).status_code,
            302,
        )
        self.req.refresh_from_db()
        self.assertEqual(self.req.request_date, date)
        edit = reverse("admin:workwear_workwearline_change", args=[line.pk])
        self.assertEqual(
            self.client.post(
                edit, {"employee": self.employee.pk, "item": self.suit.pk, "_save": "1"}
            ).status_code,
            302,
        )
        line.refresh_from_db()
        self.assertEqual(line.item, self.suit)
        self.assertTrue(
            LogEntry.objects.filter(
                user=self.admin,
                object_id=str(line.pk),
                content_type__model="workwearline",
            ).exists()
        )
        delete = reverse("admin:workwear_workwearline_delete", args=[line.pk])
        self.assertContains(
            self.client.post(delete, {"post": "yes"}, follow=True),
            "Зарегистрированная заявка не может быть пустой",
        )
        self.assertEqual(self.req.lines.count(), 1)

    def test_representative_batch_800_by_4(self):
        batch = self.employee.last_seen_import
        people = [
            Employee(
                organization=self.org,
                employee_guid=uuid4(),
                personnel_number=f"SYN{i:04}",
                full_name=f"Сотрудник {i}",
                last_seen_import=batch,
            )
            for i in range(800)
        ]
        Employee.objects.bulk_create(people, batch_size=500)
        items = [
            self.item,
            self.suit,
            WorkwearItem.objects.create(code="B", name="Ботинки", interval_days=365),
            WorkwearItem.objects.create(code="V", name="Жилет", interval_days=365),
        ]
        ids = [person.pk for person in people]
        data = {
            "employee_ids": ",".join(map(str, ids)),
            "items": [item.pk for item in items],
        }
        self.assertEqual(
            self.client.post(url("add", self.req.pk), data).status_code, 302
        )
        self.assertEqual(self.req.lines.count(), 3200)
        self.assertEqual(
            self.client.post(url("add", self.req.pk), data).status_code, 302
        )
        self.assertEqual(self.req.lines.count(), 3200)
        response = self.client.get(url("detail", self.req.pk))
        self.assertEqual(response.context["page"].paginator.count, 800)
        self.assertEqual(len(response.context["rows"]), 50)

    def test_batch_1000_by_12(self):
        batch = self.employee.last_seen_import
        people = Employee.objects.bulk_create(
            [
                Employee(
                    organization=self.org,
                    employee_guid=uuid4(),
                    personnel_number=f"LOAD{i:04}",
                    full_name=f"Сотрудник {i}",
                    last_seen_import=batch,
                )
                for i in range(1000)
            ],
            batch_size=500,
        )
        items = WorkwearItem.objects.bulk_create(
            [
                WorkwearItem(code=f"LOAD{k}", name=f"Позиция {k}", interval_days=365)
                for k in range(12)
            ]
        )
        self.assertEqual(
            self.add(people=[p.pk for p in people], items=[i.pk for i in items]), 12000
        )
        self.assertEqual(self.req.lines.count(), 12000)
        self.assertEqual(
            self.client.get(url("detail", self.req.pk)).context["employee_count"], 1000
        )
        services.register(self.req.pk, self.user, timezone.localdate())
        self.req.refresh_from_db()
        self.assertTrue(self.req.registered)

        # 12 000 строк остаются в БД, Admin никогда не формирует 12 000 форм.
        self.client.force_login(self.admin)
        change = reverse("admin:workwear_workwearrequest_change", args=[self.req.pk])
        listing = reverse("admin:workwear_workwearline_changelist")
        response = self.client.get(change)
        self.assertContains(response, "Открыть строки заявки")
        self.assertNotContains(response, "lines-TOTAL_FORMS")
        response = self.client.get(listing, {"request__id__exact": self.req.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["cl"].result_count, 12000)
        self.assertEqual(len(response.context["cl"].result_list), 100)
        self.assertEqual(response.context["cl"].paginator.num_pages, 120)
        line = self.req.lines.order_by("pk").first()
        edit = reverse("admin:workwear_workwearline_change", args=[line.pk])
        self.assertEqual(self.client.get(edit).status_code, 200)
        self.assertEqual(
            self.client.post(
                edit, {"employee": line.employee_id, "item": self.item.pk, "_save": "1"}
            ).status_code,
            302,
        )
        line.refresh_from_db()
        self.assertEqual(line.item, self.item)
        self.assertEqual(self.req.lines.count(), 12000)
        delete = reverse("admin:workwear_workwearline_delete", args=[line.pk])
        self.assertEqual(self.client.post(delete, {"post": "yes"}).status_code, 302)
        self.assertEqual(self.req.lines.count(), 11999)


class WorkwearRaces(TransactionTestCase):
    def test_overlapping_batched_adds(self):
        _org, _other, employee, second, _outsider, item, suit, _user, req = fixtures()
        barrier = Barrier(2)

        def add(ids):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return services.add_lines(req.pk, ids, [item.pk, suit.pk])
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            result = list(pool.map(add, [[employee.pk], [employee.pk, second.pk]]))
        self.assertEqual(sum(result), 4)
        self.assertEqual(req.lines.count(), 4)
