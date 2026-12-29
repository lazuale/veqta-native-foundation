"""Единый импорт: только синтетические данные."""

from datetime import timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from catalogs import imports
from catalogs.models import (
    CatalogImport,
    Department,
    Employee,
    Equipment,
    Organization,
    Position,
    current_employees,
)


class CatalogTests(TestCase):
    def setUp(self):
        (
            self.org,
            self.org2,
            self.pos,
            self.unit,
            self.root,
            self.person,
            self.person2,
            self.machine,
            self.machine2,
        ) = [uuid4() for _ in range(9)]
        self.today = timezone.localdate()

    def files(self, *, second=True, name="Тестовый сотрудник", number="001", org=None):
        org = org or self.org
        data = {
            "Positions.csv": [f"{self.pos};Водитель"],
            "Units.csv": [
                f"{self.root};01;Корень;NULL;NULL;NULL",
                f"{self.unit};02;Участок;{self.root};{self.org};Организация",
                f"{self.unit};02;Участок;{self.root};{self.org2};Вторая",
            ],
            "Employees.csv": [
                f"{self.person};{number};{name};Вахта;{self.pos};{self.unit};{org};"
                + ("Организация" if org == self.org else "Вторая"),
            ],
            "Equipment.csv": [
                f"{self.machine};Машина;Самосвал;А001;42;{self.root};{self.org};Организация",
                f"{self.machine2};Другая;Самосвал;А001;42;NULL;NULL;NULL",
            ],
        }
        if second:
            data["Employees.csv"].append(
                f"{self.person2};002;Второй;Вахта;{self.pos};NULL;{self.org};Организация"
            )
        return {
            key: (
                ";".join(imports.FILES[key]) + "\n" + "\n".join(lines) + "\n"
            ).encode()
            for key, lines in data.items()
        }

    def accept(self, *, apply=True, **kwargs):
        package = imports.parse_files(self.files(**kwargs))
        return (
            self.apply_package(package)
            if apply
            else imports.accept(package, self.today)
        )

    def apply_package(self, package, **kwargs):
        preview = imports.accept(package, self.today)
        return imports.accept(
            package,
            self.today,
            apply=True,
            expected=imports.confirmation_digest(package, self.today, preview),
            **kwargs,
        )

    def test_employee_plan_reuses_single_loaded_record_set(self):
        self.accept()
        package = imports.parse_files(self.files())
        with CaptureQueriesContext(connection) as captured:
            imports.accept(package, self.today)
        employee_selects = [
            query["sql"]
            for query in captured.captured_queries
            if query["sql"].lstrip().upper().startswith("SELECT")
            and "catalogs_employee" in query["sql"]
        ]
        self.assertEqual(len(employee_selects), 1)

    def test_unchanged_import_updates_only_import_marker(self):
        self.accept()
        package = imports.parse_files(self.files())
        with CaptureQueriesContext(connection) as captured:
            self.apply_package(package)
        employee_updates = [
            query["sql"]
            for query in captured.captured_queries
            if query["sql"].lstrip().upper().startswith("UPDATE")
            and "catalogs_employee" in query["sql"]
        ]
        self.assertEqual(len(employee_updates), 1)
        self.assertIn("last_seen_import_id", employee_updates[0])
        self.assertNotIn("full_name", employee_updates[0])
        self.assertNotIn("personnel_number", employee_updates[0])
        self.assertEqual(Employee.objects.count(), 2)
        self.assertEqual(CatalogImport.objects.count(), 2)

    def test_changed_employee_is_updated_selectively(self):
        self.accept()
        files = self.files()
        files["Employees.csv"] = files["Employees.csv"].replace(
            "Тестовый сотрудник".encode(), "Новое ФИО".encode()
        )
        package = imports.parse_files(files)
        with CaptureQueriesContext(connection) as captured:
            self.apply_package(package)
        employee_updates = [
            query["sql"]
            for query in captured.captured_queries
            if query["sql"].lstrip().upper().startswith("UPDATE")
            and "catalogs_employee" in query["sql"]
        ]
        self.assertEqual(len(employee_updates), 2)
        self.assertTrue(any("full_name" in sql for sql in employee_updates))
        self.assertTrue(any("last_seen_import_id" in sql for sql in employee_updates))
        employee = Employee.objects.get(employee_guid=self.person)
        self.assertEqual(employee.full_name, "Новое ФИО")
        self.assertEqual(employee.personnel_number, "001")

    def test_unchanged_department_parent_is_not_updated(self):
        self.accept()
        package = imports.parse_files(self.files())
        with CaptureQueriesContext(connection) as captured:
            self.apply_package(package)
        department_updates = [
            query["sql"]
            for query in captured.captured_queries
            if query["sql"].lstrip().upper().startswith("UPDATE")
            and "catalogs_department" in query["sql"]
        ]
        self.assertTrue(department_updates)
        self.assertTrue(all("parent_id" not in sql for sql in department_updates))

    def test_changed_department_parent_is_updated(self):
        self.accept()
        new_root = uuid4()
        files = self.files()
        old_root = f"{self.root};01;Корень;NULL;NULL;NULL".encode()
        new_roots = old_root + f"\n{new_root};03;Новый корень;NULL;NULL;NULL".encode()
        files["Units.csv"] = files["Units.csv"].replace(old_root, new_roots)
        old_parent = f"{self.unit};02;Участок;{self.root};".encode()
        new_parent = f"{self.unit};02;Участок;{new_root};".encode()
        files["Units.csv"] = files["Units.csv"].replace(old_parent, new_parent)
        package = imports.parse_files(files)
        self.apply_package(package)
        unit = Department.objects.get(external_id=self.unit)
        self.assertEqual(unit.parent.external_id, new_root)

    def test_changed_department_parent_can_be_cleared(self):
        self.accept()
        files = self.files()
        old_parent = f"{self.unit};02;Участок;{self.root};".encode()
        new_parent = f"{self.unit};02;Участок;NULL;".encode()
        files["Units.csv"] = files["Units.csv"].replace(old_parent, new_parent)
        package = imports.parse_files(files)
        self.apply_package(package)
        unit = Department.objects.get(external_id=self.unit)
        self.assertIsNone(unit.parent_id)

    def test_manual_nullable_relations_are_cleared_on_import(self):
        self.accept()
        manual_department = Department.objects.create(name="Ручное подразделение")
        manual_organization = Organization.objects.create(name="Ручная организация")
        Employee.objects.filter(employee_guid=self.person2).update(
            department=manual_department
        )
        Department.objects.filter(external_id=self.root).update(
            parent=manual_department
        )
        Equipment.objects.filter(external_id=self.machine2).update(
            department=manual_department, organization=manual_organization
        )
        self.accept()
        self.assertIsNone(
            Employee.objects.get(employee_guid=self.person2).department_id
        )
        self.assertIsNone(Department.objects.get(external_id=self.root).parent_id)
        equipment = Equipment.objects.get(external_id=self.machine2)
        self.assertIsNone(equipment.organization_id)
        self.assertIsNone(equipment.department_id)
        self.assertEqual(
            equipment.last_seen_import_id, CatalogImport.objects.first().pk
        )
        self.assertTrue(Department.objects.filter(pk=manual_department.pk).exists())
        self.assertTrue(Organization.objects.filter(pk=manual_organization.pk).exists())

    def test_unrelated_duplicate_personnel_number_does_not_block_import(self):
        self.accept()
        employee = Employee.objects.get(employee_guid=self.person)
        other_org = Organization.objects.create(
            name="Другая организация", external_id=uuid4()
        )
        for name, number in (
            ("Дубликат один", "777"),
            ("Дубликат два", " 777 "),
        ):
            Employee.objects.create(
                organization=other_org,
                full_name=name,
                personnel_number=number,
                employee_guid=None,
                position=employee.position,
                department=None,
            )
        report = self.accept(apply=False)
        self.assertEqual(report["employees"]["unchanged"], 2)

    def test_preview_apply_and_absence(self):
        files = self.files()
        files["Units.csv"] += (
            f"\n{uuid4()};03;Не используется;NULL;NULL;NULL\n".encode()
        )
        package = imports.parse_files(files)
        self.assertEqual(package["projection"]["excluded_departments"], 1)
        report = imports.accept(package, self.today)
        self.assertEqual(report["employees"]["new"], 2)
        self.assertFalse(Employee.objects.exists())
        imports.accept(
            package,
            self.today,
            apply=True,
            expected=imports.confirmation_digest(package, self.today, report),
        )
        employee = Employee.objects.get(employee_guid=self.person)
        self.assertEqual(employee.position_name, "Водитель")
        self.assertEqual(employee.department_name, "Участок")
        self.assertEqual(employee.schedule, "Вахта")
        self.assertEqual(
            employee.department_id, Department.objects.get(external_id=self.unit).pk
        )
        self.assertEqual(Equipment.objects.filter(inv_number="42").count(), 2)
        self.assertTrue(Equipment.objects.get(external_id=self.machine).is_active)
        self.assertFalse(Equipment.objects.get(name="Другая").is_active)
        self.assertEqual(Department.objects.count(), 2)
        self.assertEqual(Organization.objects.count(), 1)
        self.assertEqual(Position.objects.count(), 1)
        self.assertEqual(
            CatalogImport.objects.get().manifest["sha256"], package["hashes"]
        )
        employee.is_active = False
        employee.save()
        second = self.accept(second=False, number="003", name="Новое ФИО")
        employee.refresh_from_db()
        self.assertEqual(employee.full_name, "Новое ФИО")
        self.assertEqual(employee.personnel_number, "003")
        self.assertTrue(employee.is_active)
        self.assertEqual(current_employees().get().employee_guid, self.person)
        self.assertFalse(Employee.objects.get(employee_guid=self.person2).is_active)
        self.assertEqual(second["employees"]["activated"], 1)
        self.assertEqual(second["employees"]["deactivated"], 1)
        self.assertEqual(second["details"]["employees"]["missing"][0]["number"], "002")
        self.assertEqual(
            second["details"]["employees"]["restored"][0]["label"], "Новое ФИО"
        )
        self.assertEqual(
            CatalogImport.objects.first().manifest["report"]["details"],
            second["details"],
        )
        self.assertEqual(second["employees"]["missing"], 1)
        self.assertEqual(second["employees"]["changed"], 1)
        self.assertEqual(str(CatalogImport.objects.first()), str(self.today))

    def test_organizations_are_derived_from_objects_not_units(self):
        files = self.files()
        # Второе юрлицо присутствует в Units, но становится фактическим
        # только при закреплении техники.
        package = imports.parse_files(files)
        self.assertEqual(set(package["organizations"]), {str(self.org)})
        files["Equipment.csv"] = files["Equipment.csv"].replace(
            f"{self.root};{self.org};Организация".encode(),
            f"{self.root};{self.org2};Вторая".encode(),
        )
        package = imports.parse_files(files)
        self.assertEqual(set(package["organizations"]), {str(self.org), str(self.org2)})
        self.apply_package(package)
        self.assertEqual(Organization.objects.count(), 2)

    def test_equipment_activity_from_source(self):
        package = imports.parse_files(self.files())
        self.apply_package(package)
        machine = Equipment.objects.get(external_id=self.machine)
        initial_pk = machine.pk
        files = self.files()
        files["Equipment.csv"] = files["Equipment.csv"].replace(
            f"{self.root};{self.org};Организация".encode(), b"NULL;NULL;NULL"
        )
        package = imports.parse_files(files)
        report = imports.accept(package, self.today)
        self.assertTrue(Equipment.objects.get(pk=initial_pk).is_active)
        self.assertEqual(report["equipment"]["changed"], 1)
        self.assertEqual(report["equipment"]["deactivated"], 1)
        imports.accept(
            package,
            self.today,
            apply=True,
            expected=imports.confirmation_digest(package, self.today, report),
        )
        machine.refresh_from_db()
        self.assertFalse(machine.is_active)
        self.assertIsNone(machine.organization_id)
        self.accept()
        machine.refresh_from_db()
        self.assertTrue(machine.is_active)
        self.assertEqual(machine.pk, initial_pk)
        files = self.files()
        files["Equipment.csv"] = files["Equipment.csv"].replace(
            f"{self.root};{self.org};Организация".encode(),
            f"{self.root};NULL;NULL".encode(),
        )
        with self.assertRaises(ValidationError):
            imports.parse_files(files)
        files = self.files()
        files["Equipment.csv"] = b"\n".join(
            line
            for line in files["Equipment.csv"].splitlines()
            if not line.startswith(str(self.machine).encode())
        )
        self.apply_package(imports.parse_files(files))
        machine.refresh_from_db()
        self.assertFalse(machine.is_active)
        self.assertEqual(machine.pk, initial_pk)
        self.accept()
        machine.refresh_from_db()
        self.assertTrue(machine.is_active)

    def test_all_catalogs_missing_returned_and_manual_records(self):
        files = self.files()
        self.apply_package(imports.parse_files(files))
        initial = {
            "organizations": Organization.objects.get(external_id=str(self.org)),
            "positions": Position.objects.get(external_id=self.pos),
            "departments": Department.objects.get(external_id=self.unit),
            "employees": Employee.objects.get(employee_guid=self.person),
            "equipment": Equipment.objects.get(external_id=self.machine),
        }
        manual = Position.objects.create(name="Ручная должность")
        # Новый самостоятельный комплект не содержит прежних GUID.
        new_org, new_pos, new_unit, new_employee, new_machine = [
            uuid4() for _ in range(5)
        ]
        data = {
            "Positions.csv": [f"{new_pos};Другая должность"],
            "Units.csv": [f"{new_unit};99;Другой участок;NULL;NULL;NULL"],
            "Employees.csv": [
                f"{new_employee};NEW;Новый;Вахта;{new_pos};{new_unit};{new_org};Новое юрлицо"
            ],
            "Equipment.csv": [
                f"{new_machine};Новая машина;Самосвал;А002;43;{new_unit};{new_org};Новое юрлицо"
            ],
        }
        replacement = imports.parse_files(
            {
                key: (
                    ";".join(imports.FILES[key]) + "\n" + "\n".join(lines) + "\n"
                ).encode()
                for key, lines in data.items()
            }
        )
        preview = imports.accept(replacement, self.today)
        for name, obj in initial.items():
            self.assertTrue(obj.is_active)
            self.assertGreaterEqual(preview[name]["deactivated"], 1)
            self.assertIn(
                str(getattr(obj, "employee_guid", None) or obj.external_id),
                {row["guid"] for row in preview["details"][name]["missing"]},
            )
        self.assertEqual(CatalogImport.objects.count(), 1)
        self.apply_package(replacement)
        for obj in initial.values():
            obj.refresh_from_db()
            self.assertFalse(obj.is_active)
        manual.refresh_from_db()
        self.assertTrue(manual.is_active)
        returned = self.apply_package(imports.parse_files(files))
        for name, obj in initial.items():
            obj.refresh_from_db()
            self.assertTrue(obj.is_active)
            self.assertGreaterEqual(returned[name]["activated"], 1)
            self.assertTrue(returned["details"][name]["restored"])

    def test_missing_record_change_invalidates_confirmation(self):
        self.accept()
        package = imports.parse_files(self.files(second=False))
        preview = imports.accept(package, self.today)
        digest = imports.confirmation_digest(package, self.today, preview)
        Employee.objects.filter(employee_guid=self.person2).update(full_name="Изменён")
        with self.assertRaises(ValidationError):
            imports.accept(package, self.today, apply=True, expected=digest)
        self.assertEqual(CatalogImport.objects.count(), 1)
        self.assertTrue(Employee.objects.get(employee_guid=self.person2).is_active)

    def test_department_outside_projection_is_not_missing(self):
        self.accept()
        files = self.files()
        files["Employees.csv"] = files["Employees.csv"].replace(
            str(self.unit).encode(), b"NULL"
        )
        package = imports.parse_files(files)
        self.assertNotIn(self.unit, package["departments"])
        report = self.apply_package(package)
        unit = Department.objects.get(external_id=self.unit)
        self.assertTrue(unit.is_active)
        self.assertEqual(unit.last_seen_import, CatalogImport.objects.first())
        self.assertEqual(report["departments"]["missing"], 0)
        self.assertEqual(report["departments"]["outside_scope"], 1)

    def test_identity_and_date_conflicts(self):
        self.accept()
        for changes in ({"number": "002"}, {"org": self.org2}):
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                self.accept(second=False, **changes)
        package = imports.parse_files(self.files())
        for date in (self.today - timedelta(days=1), self.today + timedelta(days=1)):
            with self.assertRaises(ValidationError):
                imports.accept(package, date, apply=True)
        with self.assertRaises(ValidationError):
            imports.accept(package, self.today, apply=True, expected={})
        self.assertEqual(CatalogImport.objects.count(), 1)

    def test_manual_conflicts(self):
        position = Position.objects.create(name="Водитель")
        with self.assertRaises(ValidationError):
            self.accept()
        position.external_id = self.pos
        position.save()
        org = Organization.objects.create(name="Организация", external_id=str(self.org))
        employee = Employee.objects.create(
            organization=org, full_name="Ручной", personnel_number="001"
        )
        with self.assertRaises(ValidationError):
            self.accept()
        employee.employee_guid = self.person
        employee.save()
        self.accept()
        self.assertEqual(
            Employee.objects.get(employee_guid=self.person).pk, employee.pk
        )

    def test_bad_csv(self):
        for raw in (
            b"",
            b"wrong\nvalue\n",
            b"extId;name;name\nx;y;z\n",
            b"extId;name\nx\n",
            b"extId;name\nx;y;z\n",
            b"extId;name\nx;bad\x00\n",
        ):
            with self.subTest(raw=raw), self.assertRaises(ValidationError):
                list(imports.rows(raw, "source.csv", ("extId", "name")))
        for raw in ("not-a-guid", "00000000-0000-0000-0000-000000000000"):
            with self.assertRaises(ValidationError):
                imports.guid(raw)
        with self.assertRaises(ValidationError):
            imports.remember({"a": "one"}, "a", "two")
        with self.assertRaises(ValidationError):
            imports.value("x" * 256)
        with self.assertRaises(ValidationError):
            imports.parse_files({})

    def test_invalid_relations(self):
        for file, old, new in (
            ("Employees.csv", str(self.pos), str(uuid4())),
            ("Employees.csv", str(self.unit), str(uuid4())),
            ("Units.csv", str(self.root), str(self.unit)),
            ("Equipment.csv", "NULL;NULL;NULL", "NULL;NULL;Несуществующая"),
        ):
            files = self.files()
            files[file] = files[file].replace(old.encode(), new.encode())
            with self.subTest(file=file), self.assertRaises(ValidationError):
                imports.parse_files(files)
        files = self.files()
        files["Employees.csv"] = (
            ";".join(imports.FILES["Employees.csv"]) + "\n"
        ).encode()
        with self.assertRaises(ValidationError):
            imports.parse_files(files)

    def test_command(self):
        with TemporaryDirectory() as root:
            for name, content in self.files().items():
                Path(root, name).write_bytes(content)
            output = StringIO()
            call_command("import_catalogs", root, source_date=self.today, stdout=output)
            self.assertIn("ПРОВЕРКА БЕЗ ЗАПИСИ", output.getvalue())
            self.assertFalse(Employee.objects.exists())
            confirmation = output.getvalue().split("CONFIRM=")[1].strip()
            with self.assertRaises(CommandError):
                call_command(
                    "import_catalogs", root, source_date=self.today, apply=True
                )
            call_command(
                "import_catalogs",
                root,
                source_date=self.today,
                apply=True,
                confirm=confirmation,
                stdout=output,
            )
            self.assertNotIn("Тестовый сотрудник", output.getvalue())
            self.assertEqual(Employee.objects.count(), 2)
            Path(root, "Units.csv").unlink()
            with self.assertRaises(CommandError):
                call_command(
                    "import_catalogs", root, source_date=self.today, apply=True
                )

    def test_import_protocol_and_legacy_history(self):
        user = get_user_model().objects.create_superuser("history-admin")
        self.client.force_login(user)
        package = imports.parse_files(self.files())
        self.apply_package(package, actor=user)
        batch = CatalogImport.objects.get()
        detail = reverse("admin:catalogs_catalogimport_change", args=[batch.pk])
        response = self.client.get(detail)
        self.assertContains(response, "Протокол импорта")
        self.assertContains(response, "Контрольные суммы файлов")
        self.assertNotContains(response, "Сотрудников в выгрузке")
        self.assertContains(response, "Сотрудники")
        self.assertContains(response, "Тестовый сотрудник")
        self.assertContains(response, package["hashes"]["Employees.csv"])
        self.assertNotContains(response, batch.manifest["report"]["state"])
        self.assertRedirects(
            self.client.get(
                reverse("admin:catalogs_catalogimport_history", args=[batch.pk])
            ),
            detail,
        )
        legacy = CatalogImport.objects.create(source_date=self.today, employee_count=1)
        response = self.client.get(
            reverse("admin:catalogs_catalogimport_change", args=[legacy.pk])
        )
        self.assertContains(response, "Детализация итогов")
        self.assertContains(response, "Сотрудников в выгрузке")
        self.assertContains(
            self.client.get(reverse("admin:catalogs_catalogimport_changelist")),
            "Техника в выгрузке",
        )
        self.assertEqual(CatalogImport.objects.count(), 2)
        viewer = get_user_model().objects.create_user("history-viewer", is_staff=True)
        viewer.user_permissions.add(
            Permission.objects.get(codename="view_catalogimport")
        )
        self.client.force_login(viewer)
        response = self.client.get(detail)
        self.assertContains(response, "Сотрудники")
        self.assertNotContains(response, "Тестовый сотрудник")

    def test_admin_import_and_manual_creation(self):
        user = get_user_model().objects.create_superuser(
            "catalog-admin", password="test"
        )
        self.client.force_login(user)
        url = reverse("admin:catalogs_import")
        self.assertEqual(self.client.get(url).status_code, 200)
        files = self.files()

        def post(**extra):
            return self.client.post(
                url,
                {
                    "source_date": self.today.isoformat(),
                    **{
                        key[:-4].lower(): SimpleUploadedFile(key, data)
                        for key, data in files.items()
                    },
                    **extra,
                },
            )

        preview = post()
        self.assertEqual(preview.status_code, 200)
        self.assertContains(preview, "Результат проверки")
        self.assertContains(preview, "catalog-import.js")
        self.assertContains(preview, "Техника и оборудование")
        self.assertNotContains(preview, "<th>organizations</th>")
        self.assertFalse(Employee.objects.exists())
        token = preview.context["token"]
        self.assertTrue(token)
        self.assertContains(preview, "Тестовый сотрудник")
        self.assertContains(preview, "001")
        self.assertContains(post(apply=token), "Подтвердите полноту")
        self.assertContains(post(apply="invalid", complete_snapshot="yes"), "Ошибка")
        self.assertFalse(Employee.objects.exists())
        self.assertEqual(post(apply=token, complete_snapshot="yes").status_code, 302)
        self.assertContains(
            post(apply=token, complete_snapshot="yes"), "Нет актуального"
        )
        self.assertEqual(CatalogImport.objects.count(), 1)
        self.assertEqual(CatalogImport.objects.get().accepted_by, user)
        files = self.files(second=False, name="Изменённое ФИО")
        preview = post()
        self.assertContains(preview, "Выпали / деактивируются")
        self.assertContains(preview, "Второй")
        self.assertContains(preview, "Изменённое ФИО")
        self.assertContains(preview, "Тестовый сотрудник")
        self.assertTrue(Employee.objects.get(employee_guid=self.person2).is_active)
        self.assertEqual(
            Employee.objects.get(employee_guid=self.person).full_name,
            "Тестовый сотрудник",
        )
        self.assertEqual(CatalogImport.objects.count(), 1)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)
        self.assertEqual(
            self.client.get(reverse("admin:catalogs_employee_add")).status_code, 200
        )
        response = self.client.get(reverse("admin:catalogs_employee_changelist"))
        self.assertNotContains(response, "Наличие в 1С")
        self.assertNotContains(response, "Нет в последнем пакете")
        self.assertEqual(
            self.client.get(
                reverse("admin:catalogs_catalogimport_changelist")
            ).status_code,
            200,
        )
        self.assertContains(
            self.client.get(
                reverse(
                    "admin:catalogs_department_change",
                    args=[Department.objects.first().pk],
                )
            ),
            "GUID",
        )
        user = get_user_model().objects.create_user("limited", is_staff=True)
        self.client.force_login(user)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_admin_cleanup_preserves_data_and_access(self):
        from django.contrib import admin
        from django.test import RequestFactory

        user = get_user_model().objects.create_superuser("cleanup-admin")
        self.client.force_login(user)
        self.accept()
        self.accept(second=False)
        employee = Employee.objects.get(employee_guid=self.person)
        inactive = self.client.get(
            reverse("admin:catalogs_employee_changelist"), {"is_active__exact": "0"}
        )
        self.assertEqual(inactive.status_code, 200)
        self.assertEqual(
            list(inactive.context["cl"].result_list),
            [Employee.objects.get(employee_guid=self.person2)],
        )
        self.assertNotContains(inactive, "Наличие в 1С")
        request = RequestFactory().get("/admin/")
        request.user = user
        for model in (Organization, Department, Position, Employee, Equipment):
            instance = model.objects.first()
            model_admin = admin.site.get_model_admin(model)
            for obj in (None, instance):
                with self.subTest(model=model.__name__, add=obj is None):
                    form = model_admin.get_form(request, obj)
                    self.assertNotIn("last_seen_import", form.base_fields)
                    fieldsets = model_admin.get_fieldsets(request, obj)
                    self.assertEqual(fieldsets[-1][1]["classes"], ("collapse",))
                    self.assertNotIn(
                        "last_seen_import",
                        [f for _, opts in fieldsets for f in opts["fields"]],
                    )
                    endpoint = f"admin:catalogs_{model._meta.model_name}_" + (
                        "add" if obj is None else "change"
                    )
                    page = self.client.get(
                        reverse(endpoint, args=[] if obj is None else [obj.pk])
                    )
                    self.assertNotContains(page, "Последняя выгрузка")
                    self.assertContains(page, "Сопоставление с 1С")
        endpoint = reverse("admin:catalogs_employee_change", args=[employee.pk])
        self.assertNotContains(self.client.get(endpoint), 'name="schedule"')
        original_batch = employee.last_seen_import_id
        self.assertEqual(
            self.client.post(
                endpoint,
                {
                    "full_name": employee.full_name,
                    "personnel_number": employee.personnel_number,
                    "position": employee.position_id,
                    "department": employee.department_id,
                    "schedule": "Подмена",
                    "last_seen_import": CatalogImport.objects.last().pk,
                    "is_active": "",
                    "_save": "1",
                },
            ).status_code,
            302,
        )
        employee.refresh_from_db()
        self.assertEqual(employee.schedule, "Вахта")
        self.assertEqual(employee.last_seen_import_id, original_batch)
        self.assertTrue(employee.is_active)
        account_admin = admin.site.get_model_admin(get_user_model())
        self.assertNotIn("email", account_admin.get_form(request, user).base_fields)
        self.assertNotIn(
            "last_login", account_admin.get_form(request, user).base_fields
        )
        self.assertNotIn(
            "date_joined", account_admin.get_form(request, user).base_fields
        )
        self.assertContains(
            self.client.get(reverse("admin:accounts_user_change", args=[user.pk])),
            "История учётной записи",
        )
        self.assertEqual(
            self.client.get(reverse("admin:accounts_user_add")).status_code, 200
        )
        self.assertEqual(
            self.client.get(reverse("admin:auth_group_add")).status_code, 200
        )
