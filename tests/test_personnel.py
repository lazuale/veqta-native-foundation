"""Синтетические кадровые выгрузки; реальных персональных данных нет."""

from datetime import timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.utils import timezone

from catalogs.models import Organization
from personnel.imports import accept, parse
from personnel.models import Employee, PersonnelImport, current_employees


class PersonnelTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(
            name="Организация А", external_id="org-a"
        )
        self.org_b = Organization.objects.create(
            name="Организация Б", external_id="org-b"
        )
        self.uid = uuid4()
        self.today = timezone.localdate()

    def data(self, number="001", org="org-a", uid=None, name="Тестовый Сотрудник"):
        return {(org, number): (uid or self.uid, name, "Водитель", "Участок")}

    def publish(self, data=None, date=None):
        return accept(data or self.data(), date or self.today, apply=True)

    def test_preview_and_publish(self):
        result = accept(self.data(), self.today)
        self.assertEqual(result["new"], 1)
        self.assertFalse(Employee.objects.exists())
        self.publish()
        employee = Employee.objects.get()
        self.assertEqual(employee.personnel_number, "001")
        self.assertEqual(employee.organization, self.org)
        self.assertEqual(current_employees().get(), employee)
        self.assertEqual(PersonnelImport.objects.get().employee_count, 1)

    def test_different_number_same_guid_is_different_employee(self):
        self.publish()
        old_id = Employee.objects.get().pk
        report = self.publish(self.data(number="002"))
        self.assertEqual(report["missing_from_previous"], 1)
        self.assertEqual(Employee.objects.count(), 2)
        self.assertNotEqual(current_employees().get().pk, old_id)
        self.assertEqual(Employee.objects.get(pk=old_id).personnel_number, "001")

    def test_shared_org_key_and_case(self):
        batch = self.data() | self.data(org="org-b", uid=uuid4())
        report = self.publish(batch)
        self.assertEqual(report["numbers_in_multiple_organizations"], 1)
        self.assertEqual(current_employees().count(), 2)

    def test_updates_and_absence(self):
        self.publish(self.data() | self.data(number="002", uid=uuid4()))
        employee = Employee.objects.get(personnel_number="001")
        self.publish(self.data(name="Новое ФИО"))
        employee.refresh_from_db()
        self.assertEqual(employee.full_name, "Новое ФИО")
        self.assertEqual(Employee.objects.count(), 2)
        self.assertEqual(current_employees().count(), 1)

    def test_reject_conflicting_identity_without_changes(self):
        self.publish()
        with self.assertRaises(ValidationError):
            self.publish(self.data(uid=uuid4()))
        self.assertEqual(PersonnelImport.objects.count(), 1)
        self.assertEqual(Employee.objects.get().employee_guid, self.uid)

    def test_unmapped_organization_fails_entire_batch(self):
        with self.assertRaises(ValidationError):
            self.publish(self.data() | self.data(number="003", org="unknown"))
        self.assertFalse(PersonnelImport.objects.exists())
        self.assertFalse(Employee.objects.exists())

    def test_invalid_export_date(self):
        self.publish()
        for bad in (self.today - timedelta(days=1), self.today + timedelta(days=1)):
            with self.subTest(date=bad), self.assertRaises(ValidationError):
                self.publish(date=bad)

    def test_physical_unique_key(self):
        self.publish()
        employee = Employee.objects.get()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Employee.objects.create(
                employee_guid=uuid4(),
                organization=self.org,
                personnel_number=employee.personnel_number,
                full_name="Другой",
                last_seen_import=employee.last_seen_import,
            )

    def files(self, root, *, extra="", position=None, employee_text=None):
        pos, unit = uuid4(), uuid4()
        Path(root, "Positions.csv").write_text(
            f"extId;name\n{pos};Водитель\n", encoding="utf-8-sig"
        )
        Path(root, "Units.csv").write_text(
            f"extId;name;orgExtId;orgName\n{unit};Участок;ORG-A;А\n", encoding="utf-8"
        )
        header = "extId;tabNumber;name;positionExtId;unitExtId;orgExtId;orgName\n"
        row = f"{self.uid};001;Тестовый Сотрудник;{position or pos};{unit};ORG-A;А\n"
        Path(root, "Employees.csv").write_text(
            header + (employee_text if employee_text is not None else row) + extra,
            encoding="utf-8",
        )

    def test_csv_and_command(self):
        with TemporaryDirectory() as root:
            self.files(root)
            output = StringIO()
            call_command(
                "import_personnel", root, source_date=self.today, stdout=output
            )
            self.assertIn("ПРОВЕРКА БЕЗ ЗАПИСИ", output.getvalue())
            self.assertFalse(Employee.objects.exists())
            call_command(
                "import_personnel",
                root,
                source_date=self.today,
                apply=True,
                stdout=output,
            )
            self.assertEqual(Employee.objects.get().position_name, "Водитель")
            self.assertEqual(Employee.objects.get().department_name, "Участок")

    def test_malformed_csv_and_unknown_position(self):
        with TemporaryDirectory() as root:
            self.files(root, position=uuid4())
            with self.assertRaises(ValidationError):
                parse(root)
            self.files(root, employee_text="invalid;002\n")
            with self.assertRaises(CommandError):
                call_command(
                    "import_personnel", root, source_date=self.today, apply=True
                )
            self.assertFalse(Employee.objects.exists())

    def test_duplicate_csv_lines_and_conflicts(self):
        with TemporaryDirectory() as root:
            self.files(root)
            path = Path(root, "Employees.csv")
            content = path.read_text(encoding="utf-8")
            row = content.splitlines()[1]
            path.write_text(content + row + "\n", encoding="utf-8")
            self.assertEqual(len(parse(root)), 1)
            path.write_text(
                content + row.replace("Тестовый Сотрудник", "Другой") + "\n",
                encoding="utf-8",
            )
            with self.assertRaises(ValidationError):
                parse(root)

    def test_empty_csv_rejected(self):
        with TemporaryDirectory() as root:
            self.files(root, employee_text="")
            with self.assertRaises(ValidationError):
                parse(root)
