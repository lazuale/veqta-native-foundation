"""Границы штатных форм, прав и пакетных операций."""

from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from catalogs import imports
from catalogs.admin import OrganizationForm
from catalogs.models import PersonnelImport
from workwear import services
from workwear.forms import IdListField
from workwear.models import WorkwearRequest

from .test_workwear import fixtures, url


class WorkwearEdges(TestCase):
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

    def setUp(self):
        self.client.force_login(self.user)

    def test_registry_filters_stable_order_and_invalid_filter(self):
        services.add_lines(self.req.pk, [self.employee.pk], [self.item.pk])
        services.register(self.req.pk, self.user, timezone.localdate())
        second = WorkwearRequest.objects.create(
            organization=self.other, created_by=self.user
        )
        fourth = WorkwearRequest.objects.create(
            organization=self.org, created_by=self.user
        )
        for data, expected in (
            ({}, [fourth.pk, second.pk, self.req.pk]),
            ({"organization": self.org.pk, "status": "registered"}, [self.req.pk]),
            ({"q": str(self.req.pk)}, [self.req.pk]),
            ({"q": "Тестовое ФИО"}, [self.req.pk]),
            ({"status": "draft"}, [fourth.pk, second.pk]),
            ({"status": "bad"}, []),
            ({"organization": "invalid"}, []),
            ({"q": "x" * 201}, []),
            ({"organization": self.org.pk, "status": "bad"}, []),
        ):
            with self.subTest(data=data):
                response = self.client.get(url("registry"), data)
                self.assertEqual([r.pk for r in response.context["page"]], expected)
                if not response.context["form"].is_valid():
                    self.assertContains(response, 'role="alert"')

    def test_registry_page_fragment_and_history_restore(self):
        endpoint = url("registry")
        headers = {"HX-Request": "true"}
        full = self.client.get(endpoint, {"status": "draft"})
        partial = self.client.get(endpoint, {"status": "draft"}, headers=headers)
        restored = self.client.get(
            endpoint,
            {"status": "draft"},
            headers={**headers, "HX-History-Restore-Request": "true"},
        )
        for response in (full, partial, restored):
            self.assertEqual([r.pk for r in response.context["page"]], [self.req.pk])
            self.assertIn("HX-Request", response["Vary"])
            self.assertIn("HX-History-Restore-Request", response["Vary"])
            self.assertTemplateUsed(response, "workwear/registry_results.html")
        self.assertTemplateUsed(full, "workwear/registry.html")
        self.assertTemplateNotUsed(partial, "workwear/registry.html")
        self.assertTemplateUsed(restored, "workwear/registry.html")
        invalid = self.client.get(endpoint, {"status": "bad"}, headers=headers)
        self.assertEqual(invalid.context["page"].paginator.count, 0)
        self.assertContains(invalid, 'role="alert"')

    def test_create_uses_shared_form_and_rejects_invalid_organization(self):
        endpoint = url("create")
        response = self.client.get(endpoint)
        self.assertTemplateUsed(response, "components/form.html")
        self.assertTemplateUsed(response, "components/fields.html")
        self.assertContains(response, "Создать черновик")
        widget = response.context["form"].fields["organization"].widget
        self.assertEqual(widget.attrs["class"], "form-select")
        self.assertEqual(widget.attrs["data-searchable-select"], "true")
        before = WorkwearRequest.objects.count()
        self.other.is_active = False
        self.other.save(update_fields=["is_active"])
        response = self.client.post(endpoint, {"organization": self.other.pk})
        self.assertTemplateUsed(response, "components/form.html")
        self.assertEqual(
            response.context["form"].errors.as_data()["organization"][0].code,
            "invalid_choice",
        )
        self.assertEqual(WorkwearRequest.objects.count(), before)

    def test_selection_and_history_use_shared_page(self):
        endpoint = url("preview", self.req.pk)
        response = self.client.get(endpoint)
        self.assertTemplateUsed(response, "workwear/selection_page.html")
        self.assertContains(response, 'data-bs-toggle="collapse"')
        self.assertContains(response, 'id="workwear-preview"')
        response = self.client.get(
            endpoint,
            {"employee_ids": f"{self.employee.pk},{self.outsider.pk}"},
        )
        self.assertEqual(response.context["selected_objects"], [self.employee])
        self.assertContains(response, "недоступные сотрудники")
        self.assertTemplateUsed(
            self.client.get(endpoint), "workwear/selection_page.html"
        )
        self.assertFalse(self.req.lines.exists())
        services.add_lines(self.req.pk, [self.employee.pk], [self.item.pk])
        services.register(self.req.pk, self.user, timezone.localdate())
        response = self.client.get(endpoint)
        self.assertContains(response, "уже зарегистрирована")
        self.assertNotContains(response, "data-workwear-selection")
        history = self.client.get(
            url("employee_history", self.employee.pk),
        )
        self.assertTemplateUsed(history, "workwear/history.html")
        self.assertTemplateUsed(history, "workwear/history_table.html")
        self.assertContains(history, self.item.name)

    def test_full_page_preview_preserves_selection(self):
        response = self.client.post(
            url("preview", self.req.pk),
            {"paste": self.employee.personnel_number, "items": [self.item.pk]},
        )
        self.assertTemplateUsed(response, "workwear/selection_page.html")
        self.assertTemplateUsed(response, "workwear/preview_result.html")
        self.assertEqual(response.context["new_count"], 1)
        self.assertEqual(
            response.context["selection"].data["paste"], self.employee.personnel_number
        )
        self.assertContains(response, 'id="workwear-preview"')
        self.assertFalse(self.req.lines.exists())

    def test_exclusion_from_group_recalculates_selection_without_writes(self):
        response = self.client.post(
            url("preview", self.req.pk),
            {
                "group": "on",
                "excluded_ids": str(self.employee.pk),
                "items": [self.item.pk],
            },
            headers={"HX-Request": "true", "HX-Target": "#workwear-preview"},
        )
        self.assertEqual(response.context["new_count"], 1)
        self.assertEqual(response.context["selected_count"], 1)
        self.assertEqual(list(response.context["excluded_people"]), [self.employee])
        self.assertEqual(
            response.context["add"].initial["employee_ids"], str(self.second.pk)
        )
        self.assertFalse(self.req.lines.exists())

    def test_date_preview_is_read_only_and_registration_returns_marker(self):
        day = timezone.localdate()
        previous = WorkwearRequest.objects.create(
            organization=self.org, created_by=self.user
        )
        for req in (previous, self.req):
            services.add_lines(req.pk, [self.employee.pk], [self.item.pk])
        services.register(previous.pk, self.user, day)
        endpoint = url("register", self.req.pk)
        modal = {"HX-Request": "true", "HX-Target": "#action-modal-content"}
        summary = {"HX-Request": "true", "HX-Target": "#workwear-registration-summary"}
        response = self.client.get(endpoint, headers=modal)
        self.assertTemplateUsed(response, "workwear/registration_modal.html")
        self.assertEqual(response.context["repeat_count"], 1)
        date = day - timedelta(days=1)
        response = self.client.get(
            endpoint, {"request_date": date.isoformat()}, headers=summary
        )
        self.assertTemplateUsed(response, "workwear/registration_summary.html")
        self.assertEqual(response.context["repeat_count"], 0)
        self.assertEqual(response.context["day"], date)
        response = self.client.get(endpoint, {"request_date": "bad"}, headers=summary)
        self.assertContains(response, "Укажите допустимую дату")
        self.req.refresh_from_db()
        self.assertFalse(self.req.registered)
        response = self.client.post(
            endpoint, {"request_date": date.isoformat()}, headers=modal
        )
        self.assertTemplateUsed(response, "components/action_saved.html")
        self.req.refresh_from_db()
        self.assertEqual(self.req.request_date, date)
        self.assertTrue(self.req.registered)

    def test_selection_rejects_bad_ids_and_redisplays_valid_selection(self):
        response = self.client.post(
            url("preview", self.req.pk),
            {"employee_ids": str(self.outsider.pk), "items": [self.item.pk]},
        )
        self.assertContains(response, "недоступные сотрудники")
        for value in ("invalid", "9223372036854775808"):
            response = self.client.post(
                url("preview", self.req.pk),
                {"employee_ids": value, "items": [self.item.pk]},
            )
            self.assertContains(response, "Некорректный")
        response = self.client.post(
            url("preview", self.req.pk), {"employee_ids": str(self.employee.pk)}
        )
        self.assertEqual(list(response.context["selected_objects"]), [self.employee])
        self.assertFalse(self.req.lines.exists())
        with self.assertRaises(ValidationError):
            IdListField().clean("9223372036854775808")

    def test_empty_or_stale_batch_is_not_a_write(self):
        for data in (
            {"items": [self.item.pk]},
            {"employee_ids": str(self.outsider.pk), "items": [self.item.pk]},
        ):
            self.assertContains(
                self.client.post(url("add", self.req.pk), data), "alert-danger"
            )
        self.assertFalse(self.req.lines.exists())
        self.assertContains(
            self.client.post(url("remove", self.req.pk), {}), "Выберите сотрудников"
        )
        with self.assertRaises(ValidationError):
            services.add_lines(999999, [self.employee.pk], [self.item.pk])
        self.assertFalse(self.req.lines.exists())

    def test_remove_normal_post_and_invalid_item(self):
        services.add_lines(self.req.pk, [self.employee.pk], [self.item.pk])
        response = self.client.post(
            url("remove", self.req.pk), {"all_employees": "on", "items": [self.suit.pk]}
        )
        self.assertContains(response, "Проверьте выбранные позиции")
        response = self.client.post(
            url("remove", self.req.pk), {"all_employees": "on", "all_items": "on"}
        )
        self.assertRedirects(response, url("detail", self.req.pk))
        self.assertFalse(self.req.lines.exists())

    def test_registered_refusals_and_future_form(self):
        future = timezone.localdate() + timedelta(days=1)
        self.assertContains(
            self.client.post(
                url("register", self.req.pk), {"request_date": future.isoformat()}
            ),
            "не может быть в будущем",
        )
        services.add_lines(self.req.pk, [self.employee.pk], [self.item.pk])
        services.register(self.req.pk, self.user, timezone.localdate())
        response = self.client.post(url("preview", self.req.pk), {})
        self.assertContains(response, "уже зарегистрирована")
        self.assertEqual(
            self.client.get(url("employee_options", self.req.pk), {"q": "001"}).json(),
            {"results": []},
        )
        for action, data in (
            ("add", {"employee_ids": str(self.employee.pk), "items": [self.item.pk]}),
            ("remove", {"all_employees": "on", "all_items": "on"}),
            ("delete", {}),
        ):
            self.assertContains(
                self.client.post(url(action, self.req.pk), data),
                "Заявка зарегистрирована",
            )
        self.assertEqual(self.req.lines.count(), 1)

    def test_read_without_permission_and_hidden_select(self):
        bare = get_user_model().objects.create_user("wear-noperm")
        self.client.force_login(bare)
        for name, pk in (
            ("registry", None),
            ("detail", self.req.pk),
            ("employee_history", self.employee.pk),
        ):
            self.assertEqual(self.client.get(url(name, pk)).status_code, 403)
        bare.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="workwear", codename="change_workwearrequest"
            )
        )
        self.assertContains(
            self.client.get(url("detail", self.req.pk)), "Зарегистрировать заявку"
        )
        self.assertNotContains(
            self.client.get(url("detail", self.req.pk)), "Добавить сотрудников"
        )

    def test_native_admin_cross_org_and_date_refusal(self):
        services.add_lines(self.req.pk, [self.employee.pk], [self.item.pk])
        services.register(self.req.pk, self.user, timezone.localdate())
        admin = get_user_model().objects.create_superuser(
            "wear-edges-admin", password="test-only"
        )
        self.client.force_login(admin)
        endpoint = reverse("admin:workwear_workwearrequest_change", args=[self.req.pk])
        line = self.req.lines.get()
        edit = reverse("admin:workwear_workwearline_change", args=[line.pk])
        data = {"employee": self.outsider.pk, "item": self.item.pk, "_save": "1"}
        self.assertContains(
            self.client.post(edit, data), "Сотрудник должен принадлежать"
        )
        self.assertContains(
            self.client.post(
                endpoint,
                {
                    "request_date": (
                        timezone.localdate() + timedelta(days=1)
                    ).isoformat(),
                    "_save": "1",
                },
            ),
            "не позже сегодняшней",
        )
        line.refresh_from_db()
        self.assertEqual(line.employee, self.employee)

    def test_org_key_native_normalization(self):
        form = OrganizationForm(
            {"name": "Новая организация", "external_id": "  ORG-X  ", "is_active": "on"}
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().external_id, "org-x")
        form = OrganizationForm(
            {"name": "Без ключа", "external_id": "", "is_active": "on"}
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertIsNone(form.save().external_id)


class PersonnelEdges(TestCase):
    def test_invalid_csv_inputs_and_empty_import(self):
        with TemporaryDirectory() as root:
            path = Path(root, "source.csv")
            for data in (
                "wrong\nvalue\n",
                "extId;name;name\nx;y;z\n",
                "extId;name\nx\n",
                "extId;name\nx;y;z\n",
                "extId;name\nx;bad\x00\n",
            ):
                path.write_text(data, encoding="utf-8")
                with self.subTest(data=data), self.assertRaises(ValidationError):
                    list(imports.rows(root, "source.csv", ("extId", "name")))
        with self.assertRaises(ValidationError):
            imports.guid("not-a-guid")
        with self.assertRaises(ValidationError):
            imports.remember({"a": "one"}, "a", "two")
        with self.assertRaises(ValidationError):
            imports.accept({}, timezone.localdate(), apply=True)

    def test_bad_employee_fields_and_optional_fields(self):
        with TemporaryDirectory() as root:
            root = Path(root)
            position, unit = uuid4(), uuid4()
            (root / "Positions.csv").write_text(
                f"extId;name\n{position};{'x' * 256}\n", encoding="utf-8"
            )
            (root / "Units.csv").write_text(
                f"extId;name;orgExtId;orgName\n{unit};Участок;ORG;Орг\n",
                encoding="utf-8",
            )
            employee_path = root / "Employees.csv"
            header = "extId;tabNumber;name;positionExtId;unitExtId;orgExtId;orgName\n"
            identifier = uuid4()
            for row in (
                f"{identifier};;ФИО;;;ORG;Орг",
                f"{identifier};001;ФИО;{position};;ORG;Орг",
            ):
                employee_path.write_text(header + row + "\n", encoding="utf-8")
                with self.assertRaises(ValidationError):
                    imports.parse(root)
            employee_path.write_text(
                header
                + f"{identifier};001;ФИО;;;ORG;Орг\n{identifier};001;ФИО;;{unit};ORG;Орг\n",
                encoding="utf-8",
            )
            self.assertEqual(
                imports.parse(root)[("org", "001")], (identifier, "ФИО", "", "Участок")
            )
        batch = PersonnelImport(source_date=timezone.localdate())
        self.assertEqual(str(batch), str(timezone.localdate()))
