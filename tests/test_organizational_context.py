from django.test import TestCase

from activity.forms import WorkForm
from activity.models import Work
from catalogs.models import (
    Department,
    Direction,
    Employee,
    Equipment,
    OperationKind,
    Organization,
    current_equipment,
)
from catalogs.scope import actual_pairs, descendants, used_tree_ids
from tests.test_workflows import REGULAR, actor


class OrganizationalContextTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = Organization.objects.create(name="A")
        cls.b = Organization.objects.create(name="B")
        cls.root = Department.objects.create(name="Root")
        cls.left = Department.objects.create(name="Left", parent=cls.root)
        cls.right = Department.objects.create(name="Right", parent=cls.root)
        cls.unused = Department.objects.create(name="Unused")
        cls.employee = Employee.objects.create(
            full_name="Synthetic",
            personnel_number="1",
            organization=cls.a,
            department=cls.left,
        )
        cls.machine = Equipment.objects.create(
            name="Machine", organization=cls.b, department=cls.right
        )
        cls.retired = Equipment.objects.create(name="Retired")
        cls.direction = Direction.objects.create(name="Direction", code="direction")
        cls.operation = OperationKind.objects.create(name="Operation", code="operation")
        cls.user = actor("scope", *REGULAR)

    def data(self, org, department):
        return {
            "direction": self.direction.pk,
            "operation_kind": self.operation.pk,
            "priority": "normal",
            "organizations": [org.pk],
            "departments": [department.pk],
        }

    def test_aggregate_and_hierarchy(self):
        with self.assertNumQueries(1):
            self.assertEqual(
                set(actual_pairs()),
                {(self.a.pk, self.left.pk), (self.b.pk, self.right.pk)},
            )
        self.assertEqual(
            descendants(self.root.pk), {self.root.pk, self.left.pk, self.right.pk}
        )
        self.assertEqual(descendants(self.root.pk, exact=True), {self.root.pk})
        self.assertEqual(
            used_tree_ids({self.left.pk, self.right.pk}),
            {self.root.pk, self.left.pk, self.right.pk},
        )
        self.assertEqual(list(current_equipment()), [self.machine])
        self.retired.organization = self.a
        self.retired.department = self.left
        self.retired.save(update_fields=["organization", "department"])
        self.assertTrue(current_equipment().filter(pk=self.retired.pk).exists())
        self.retired.is_active = False
        self.retired.save(update_fields=["is_active"])
        self.assertFalse(current_equipment().filter(pk=self.retired.pk).exists())

    def test_current_choices_and_preserved_context(self):
        form = WorkForm(data=self.data(self.a, self.left), user=self.user)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertSetEqual(
            set(form.fields["departments"].queryset.values_list("pk", flat=True)),
            {self.left.pk, self.right.pk},
        )
        self.assertFalse(
            WorkForm(data=self.data(self.a, self.root), user=self.user).is_valid()
        )
        self.assertFalse(
            WorkForm(data=self.data(self.a, self.right), user=self.user).is_valid()
        )
        work = Work.objects.create(
            creator=self.user, direction=self.direction, operation_kind=self.operation
        )
        work.organizations.add(self.a)
        work.departments.add(self.left)
        self.employee.department = self.right
        self.employee.save(update_fields=["department"])
        self.assertFalse(
            WorkForm(data=self.data(self.a, self.left), user=self.user).is_valid()
        )
        changed = WorkForm(
            data=self.data(self.a, self.left), instance=work, user=self.user
        )
        self.assertTrue(changed.is_valid(), changed.errors)
        self.assertEqual(list(work.departments.all()), [self.left])
