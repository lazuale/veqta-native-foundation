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

    def test_department_choices_use_only_catalog_name(self):
        from activity.forms import WorkFilter
        from documents.forms import DocumentFilter, DocumentForm

        for form in (WorkForm(user=self.user), DocumentForm()):
            field = form.fields["departments"]
            choices = {value.value: str(label) for value, label in field.choices}
            self.assertEqual(
                choices, {self.left.pk: self.left.name, self.right.pk: self.right.name}
            )
        for form in (WorkFilter(), DocumentFilter()):
            field = form.fields["department"]
            choices = {
                value.value: str(label) for value, label in field.choices if value != ""
            }
            self.assertEqual(
                choices,
                {
                    self.root.pk: self.root.name,
                    self.left.pk: self.left.name,
                    self.right.pk: self.right.name,
                },
            )

    def test_admin_aggregate_filters_and_statuses(self):
        from django.contrib.auth import get_user_model
        from django.urls import reverse

        admin = get_user_model().objects.create_superuser("scope-admin")
        self.client.force_login(admin)
        partial = Equipment.objects.create(name="Partial", organization=self.a)
        for params, expected in (
            ({"usage": "direct"}, {self.left.pk, self.right.pk}),
            ({"usage": "parent"}, {self.root.pk}),
            ({"usage": "retained"}, {self.unused.pk}),
            ({"actual_organization": self.a.pk}, {self.left.pk, self.root.pk}),
        ):
            response = self.client.get(
                reverse("admin:catalogs_department_changelist"), params
            )
            self.assertEqual(response.status_code, 200)
            self.assertSetEqual(
                {row.pk for row in response.context["cl"].result_list}, expected
            )
        for status, expected in (
            ("assigned", self.machine),
            ("retired", self.retired),
            ("incomplete", partial),
        ):
            response = self.client.get(
                reverse("admin:catalogs_equipment_changelist"), {"assignment": status}
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(list(response.context["cl"].result_list), [expected])

    def test_bounded_aggregate_at_realistic_scale(self):
        from time import perf_counter

        Employee.objects.bulk_create(
            [
                Employee(
                    full_name="Synthetic",
                    personnel_number=f"scale-{i}",
                    organization=self.a,
                    department=self.left,
                )
                for i in range(9525)
            ],
            batch_size=500,
        )
        Equipment.objects.bulk_create(
            [
                Equipment(name="Synthetic", organization=self.b, department=self.right)
                for _ in range(2976)
            ]
            + [Equipment(name="Departed") for _ in range(111)],
            batch_size=500,
        )
        started = perf_counter()
        with self.assertNumQueries(1):
            self.assertSetEqual(
                set(actual_pairs()),
                {(self.a.pk, self.left.pk), (self.b.pk, self.right.pk)},
            )
        print(
            f"A06 scope: 9526 employees, 3089 equipment, 1 query, {(perf_counter() - started) * 1000:.2f} ms"
        )

    def test_subtree_registry_and_exact_filter(self):
        from activity.forms import WorkFilter
        from activity.queries import work_filters, work_queryset
        from catalogs.models import DocumentKind
        from documents.forms import DocumentFilter
        from documents.models import Document
        from documents.queries import archive_queryset

        work = Work.objects.create(
            creator=self.user, direction=self.direction, operation_kind=self.operation
        )
        work.departments.add(self.left, self.right)
        kind = DocumentKind.objects.create(code="test-scope", name="Test")
        document = Document.objects.create(
            direction=self.direction,
            document_kind=kind,
            registrar=self.user,
            file="synthetic.pdf",
            size_bytes=1,
            sha256="0" * 64,
        )
        document.departments.add(self.left, self.right)
        for exact in (False, True):
            inputs = {
                "department": self.root.pk,
                "scope": "all",
                "department_exact": exact,
            }
            form = WorkFilter(inputs)
            self.assertTrue(form.is_valid(), form.errors)
            self.assertEqual(
                list(work_filters(work_queryset(), form.cleaned_data, self.user)),
                [] if exact else [work],
            )
            form = DocumentFilter(inputs)
            self.assertTrue(form.is_valid(), form.errors)
            self.assertEqual(
                list(archive_queryset(form.cleaned_data)), [] if exact else [document]
            )
