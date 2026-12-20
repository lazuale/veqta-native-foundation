"""Границы штатных форм, прав и пакетных операций, обнаруженные в CI №51."""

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

from activity.admin import OrganizationForm
from personnel import imports
from personnel.models import PersonnelImport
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
            ({"status": "bad"}, [fourth.pk, second.pk, self.req.pk]),
        ):
            with self.subTest(data=data):
                response = self.client.get(url("registry"), data)
                self.assertEqual([r.pk for r in response.context["page_obj"]], expected)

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
            self.client.get(url("detail", self.req.pk)), "Проверить и добавить"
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
        data = {
            "request_date": timezone.localdate().isoformat(),
            "lines-TOTAL_FORMS": "1",
            "lines-INITIAL_FORMS": "1",
            "lines-0-id": line.pk,
            "lines-0-request": self.req.pk,
            "lines-0-employee": self.outsider.pk,
            "lines-0-item": self.item.pk,
            "_save": "1",
        }
        self.assertContains(
            self.client.post(endpoint, data), "Сотрудник должен принадлежать"
        )
        data["lines-0-employee"] = self.employee.pk
        data["request_date"] = (timezone.localdate() + timedelta(days=1)).isoformat()
        self.assertContains(self.client.post(endpoint, data), "не позже сегодняшней")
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
