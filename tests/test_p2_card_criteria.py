import json
from copy import deepcopy
from tempfile import TemporaryDirectory

from django import forms
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError, connection, transaction
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from activity.criteria import replace_criteria
from activity.forms import WorkFilter, WorkForm
from activity.models import Work, WorkDocument, WorkEmployee, WorkSubject
from activity.originals import (
    bind_context_token,
    checked_document_context,
    context_token,
    inherited_criteria,
)
from activity.queries import work_filters
from catalogs.card_criteria import ACTIONS, SUBJECT_CODES, validate_criteria
from catalogs.card_forms import _configure_confirmation_fields
from catalogs.card_payload import validate_payload
from catalogs.card_queries import address_match
from catalogs.card_snapshot import normalize_payload, snapshot
from catalogs.models import (
    Department,
    Direction,
    DocumentKind,
    Employee,
    Equipment,
    OperationKind,
    Organization,
)
from documents.criteria import replace_criteria as replace_document_criteria
from documents.forms import ContextOriginalForm, DocumentFilter, DocumentForm
from documents.models import Document
from documents.queries import archive_queryset

from .test_workflows import REGULAR, actor, route


class P2CriteriaTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = actor("p2-local")
        cls.organization = Organization.objects.create(name="Synthetic")
        cls.a = Employee.objects.create(
            organization=cls.organization, personnel_number="A", full_name="Synthetic A"
        )
        cls.b = Employee.objects.create(
            organization=cls.organization, personnel_number="B", full_name="Synthetic B"
        )
        cls.operation = OperationKind.objects.get(code="timesheet_operations")

    def work(self):
        return Work.objects.create(
            creator=self.user,
            direction=self.operation.direction,
            operation_kind=self.operation,
        )

    def payload(self, mappings):
        return {
            "action": "correct",
            "systems": "one_c",
            "discrepancies": [],
            "personnel_effective_on": None,
            "subjects": [{"code": "ts_hours"}, {"code": "ts_unpaid_leave"}],
            "employees": [
                {
                    "object_id": person.pk,
                    "subjects": [
                        {
                            "code": code,
                            "period_start": "2026-12-01",
                            "period_end": "2026-12-02",
                        }
                    ]
                    if code
                    else [],
                }
                for person, code in mappings
            ],
            "equipment": [],
        }

    def test_address_policy_is_rendered_from_server_for_both_owners(self):
        user = actor("p2-address-policy", "view_employee", "view_equipment")
        for form_type in (WorkForm, DocumentForm):
            form = form_type(user=user)
            for field in ("card_employees", "card_equipment"):
                with self.subTest(owner=form_type.__name__, field=field):
                    self.assertEqual(
                        form.fields[field].widget.attrs["data-card-search-url"],
                        reverse(
                            "card_address_options", args=[field.removeprefix("card_")]
                        ),
                    )
                    self.assertEqual(
                        json.loads(
                            form.fields[field].widget.attrs["data-card-forbidden"]
                        ),
                        ["admission_suspension", "incidents"],
                    )

    def test_registry_address_search_urls(self):
        user = actor("p2-search-url", "view_employee", "view_equipment")
        for form_type in (WorkFilter, DocumentFilter):
            form = form_type({}, user=user)
            for field, collection in (
                ("employee_id", "employees"),
                ("equipment_id", "equipment"),
            ):
                with self.subTest(owner=form_type.__name__, field=field):
                    self.assertEqual(
                        form.fields[field].widget.attrs["data-card-search-url"],
                        reverse("card_address_options", args=[collection]),
                    )

    def test_forged_address_policy_does_not_bypass_server(self):
        user = actor("p2-forged-policy", *REGULAR, "view_employee")
        operation = OperationKind.objects.get(code="admission_suspension")
        for direction, kind, subjects in (
            (Direction.objects.get(code="incidents"), "", []),
            (operation.direction, operation.pk, ["admission_check"]),
        ):
            with self.subTest(direction=direction.code, operation=kind):
                form = WorkForm(
                    data={
                        "direction": direction.pk,
                        "operation_kind": kind,
                        "priority": "normal",
                        "card_present": "True",
                        "card_subjects": subjects,
                        "card_employees": json.dumps(
                            [{"object_id": self.a.pk, "subjects": []}]
                        ),
                        "data-card-forbidden": "[]",
                    },
                    user=user,
                )
                self.assertFalse(form.is_valid(), form.errors)
                self.assertIn("отдельного допуска P3", str(form.errors))

    def test_bound_labels_preserve_selection_without_exposing_inactive_objects(self):
        other = Organization.objects.create(name="Other synthetic")
        same = Employee.objects.create(
            organization=other, full_name=self.a.full_name, personnel_number="A"
        )
        self.b.is_active = False
        self.b.save(update_fields=["is_active"])
        user = actor("p2-bound-label", "add_work", "view_employee")
        rows = [
            {"object_id": person.pk, "subjects": []}
            for person in (self.a, same, self.b)
        ]
        for form_type in (WorkForm, DocumentForm):
            with self.subTest(form=form_type.__name__):
                form = form_type({"card_employees": json.dumps(rows)}, user=user)
                labels = json.loads(
                    form.fields["card_employees"].widget.attrs["data-card-labels"]
                )
                self.assertEqual(labels[str(self.a.pk)], "Synthetic A · A · Synthetic")
                self.assertEqual(
                    labels[str(same.pk)], "Synthetic A · A · Other synthetic"
                )
                self.assertNotIn(str(self.b.pk), labels)
                self.assertFalse(form.is_valid())
        malformed = WorkForm({"card_employees": "{"}, user=user)
        self.assertEqual(
            json.loads(
                malformed.fields["card_employees"].widget.attrs["data-card-labels"]
            ),
            {},
        )
        for bad_rows in (
            {},
            [None, {"object_id": True}, {"object_id": 2**63}, {"object_id": 0}],
            rows * 334,
        ):
            form = WorkForm({"card_employees": json.dumps(bad_rows)}, user=user)
            self.assertEqual(
                json.loads(
                    form.fields["card_employees"].widget.attrs["data-card-labels"]
                ),
                {},
            )
        denied = WorkForm({"card_employees": json.dumps(rows)}, user=self.user)
        self.assertNotIn("card_employees", denied.fields)

    def test_bulk_address_validation_and_writes_do_not_scale_per_row(self):
        people = Employee.objects.bulk_create(
            [
                Employee(
                    organization=self.organization,
                    personnel_number=f"BULK{i}",
                    full_name=f"Bulk {i}",
                )
                for i in range(60)
            ]
        )
        department = Department.objects.create(name="Bulk department")
        measurements = []
        for count in (15, 60):
            payload = self.payload([(person, "ts_hours") for person in people[:count]])
            for row in payload["employees"]:
                row.update(
                    organization_at_id=self.organization.pk,
                    department_at_id=department.pk,
                    affiliation_on="2026-12-01",
                )
            work = self.work()
            with CaptureQueriesContext(connection) as validation:
                validate_payload(payload, "timesheet_operations", required=True)
            with CaptureQueriesContext(connection) as writes:
                replace_criteria(work, payload)
            measurements.append((len(validation), len(writes)))
            self.assertEqual(work.employee_links.count(), count)
            actual = snapshot(work)
            self.assertEqual(len(actual["employees"]), count)
            self.assertTrue(
                all(len(row["subjects"]) == 1 for row in actual["employees"])
            )
        self.assertEqual(measurements[0], measurements[1])
        self.assertLessEqual(measurements[1][0], 4)
        self.assertLess(measurements[1][1], 30)

    def test_snapshot_projection_keeps_exact_payload_in_three_queries(self):
        people = Employee.objects.bulk_create(
            [
                Employee(
                    organization=self.organization,
                    personnel_number=f"SNAP-{i}",
                    full_name=f"Snapshot {i}",
                )
                for i in range(100)
            ]
        )
        department = Department.objects.create(name="Snapshot department")
        equipment = Equipment.objects.create(
            name="Snapshot equipment",
            organization=self.organization,
            department=department,
            inv_number="SNAP-E",
        )
        for count in (0, 1, 15, 100):
            with self.subTest(count=count):
                work = self.work()
                payload = self.payload(
                    [
                        (person, "ts_hours" if i % 2 else None)
                        for i, person in enumerate(people[:count])
                    ]
                )
                if count:
                    payload["equipment"] = [
                        {
                            "object_id": equipment.pk,
                            "organization_at_id": self.organization.pk,
                            "department_at_id": department.pk,
                            "affiliation_on": "2026-12-01",
                            "subjects": [
                                {"code": "ts_unpaid_leave"},
                                {"code": "ts_hours"},
                            ],
                        }
                    ]
                replace_criteria(work, payload)
                with self.assertNumQueries(3):
                    actual = snapshot(work)
                self.assertEqual(actual, normalize_payload(payload))
                document = Document.objects.create(
                    direction=self.operation.direction,
                    operation_kind=self.operation,
                    document_kind=DocumentKind.objects.get(code="memo"),
                    registrar=self.user,
                    original_name=f"snapshot-{count}.txt",
                    file=f"synthetic/snapshot-{count}",
                    sha256="a" * 64,
                    size_bytes=1,
                )
                inherited = inherited_criteria(actual)
                if count:
                    inherited["subjects"][0]["origin"] = "confirmed"
                    inherited["equipment"][0]["origin"] = "confirmed"
                    next(
                        item
                        for item in inherited["equipment"][0]["subjects"]
                        if item["code"] == inherited["subjects"][0]["code"]
                    )["origin"] = "confirmed"
                replace_document_criteria(document, inherited)
                with self.assertNumQueries(3):
                    actual_document = snapshot(document, document=True)
                self.assertEqual(actual_document, normalize_payload(inherited))

    def test_verified_context_and_child_projection_are_reused(self):
        work = self.work()
        replace_criteria(work, self.payload([(self.a, "ts_hours")]))
        payload = inherited_criteria(snapshot(work))
        user = actor("p2-context-reuse", *REGULAR, "view_employee")
        user.has_perm("catalogs.view_employee")
        form = forms.Form()
        form.inline_uploads = {
            "basis": ContextOriginalForm(),
            "result": ContextOriginalForm(),
        }
        with self.assertNumQueries(3):
            bind_context_token(form, work, user, payload=payload)
        for child in form.inline_uploads.values():
            choices = json.loads(
                child.fields["address_subset"].widget.attrs["data-inline-context"]
            )
            self.assertEqual(choices["employees"][0]["object_id"], self.a.pk)
        bound = forms.Form({"context_token": form.initial["context_token"]})
        with self.assertNumQueries(5):
            self.assertEqual(checked_document_context(bound, work), payload)
        replace_criteria(work, self.payload([(self.b, "ts_hours")]))
        self.assertIsNone(checked_document_context(bound, work))

    def test_dictionary(self):
        self.assertEqual(len(SUBJECT_CODES), 57)
        self.assertEqual(len(set(SUBJECT_CODES)), 57)
        self.assertEqual(
            len({action for values in ACTIONS.values() for action in values}), 8
        )
        with self.assertRaises(ValidationError):
            validate_criteria(
                "operational_accounting",
                ["fuel_transfer"],
                action="correct",
                work=True,
                required=True,
            )

    def test_exact_address_and_date(self):
        first, second, third = self.work(), self.work(), self.work()
        replace_criteria(
            first,
            self.payload([(self.a, "ts_hours"), (self.b, "ts_unpaid_leave")]),
            required=True,
        )
        replace_criteria(
            second, self.payload([(self.a, "ts_unpaid_leave")]), required=True
        )
        replace_criteria(third, self.payload([(self.a, None)]), required=True)
        predicate = address_match(
            WorkEmployee,
            "work",
            "employee",
            object_id=self.a.pk,
            subject="ts_unpaid_leave",
            start="2026-12-01",
            end="2026-12-02",
        )
        self.assertEqual(
            list(Work.objects.filter(predicate).values_list("pk", flat=True)),
            [second.pk],
        )
        self.assertEqual(Work.objects.count(), 3)
        self.assertEqual(
            snapshot(first)["employees"][0]["subjects"][0]["code"], "ts_hours"
        )

    def test_reject_unselected_subject(self):
        work = self.work()
        payload = self.payload([(self.a, "ts_vacation")])
        with self.assertRaises(ValidationError):
            replace_criteria(work, payload, required=True)
        self.assertFalse(work.subjects.exists())

    def test_db_constraints(self):
        work = self.work()
        WorkSubject.objects.create(work=work, code="ts_hours")
        with self.assertRaises(IntegrityError), transaction.atomic():
            WorkSubject.objects.create(work=work, code="ts_hours")
        with self.assertRaises(IntegrityError), transaction.atomic():
            Work.objects.filter(pk=work.pk).update(
                discrepancies=["duplicate_record", "duplicate_record"]
            )
        with self.assertRaises(IntegrityError), transaction.atomic():
            WorkEmployee.objects.create(
                work=work, employee=self.a, organization_at=self.organization
            )

    def test_mixed_package_counts_and_inherited_document_precision(self):
        people = [self.a, self.b] + [
            Employee.objects.create(
                organization=self.organization,
                personnel_number=f"M-{index}",
                full_name=f"Synthetic {index}",
            )
            for index in range(13)
        ]
        work = self.work()
        payload = self.payload(
            [
                (person, "ts_hours" if index % 2 == 0 else "ts_unpaid_leave")
                for index, person in enumerate(people)
            ]
        )
        replace_criteria(work, payload, required=True)
        documents = []
        for index in range(3):
            doc = Document.objects.create(
                direction=self.operation.direction,
                operation_kind=self.operation,
                document_kind=DocumentKind.objects.get(code="memo"),
                registrar=self.user,
                original_name=f"synthetic-{index}.txt",
                file=f"originals/p2-synthetic-{index}",
                sha256="a" * 64,
                size_bytes=1,
            )
            replace_document_criteria(doc, inherited_criteria(snapshot(work)))
            WorkDocument.objects.create(work=work, document=doc, purpose="basis")
            documents.append(doc)
        filters = {
            "scope": "all",
            "status": "all",
            "employee_id": self.a.pk,
            "subject_code": "ts_hours",
        }
        self.assertEqual(
            work_filters(Work.objects.all(), filters, self.user).count(), 1
        )
        self.assertEqual(
            work_filters(
                Work.objects.all(),
                {**filters, "subject_code": "ts_unpaid_leave"},
                self.user,
            ).count(),
            0,
        )
        doc_filters = {
            "employee_id": self.a.pk,
            "subject_code": "ts_hours",
            "sort": "new",
        }
        self.assertEqual(archive_queryset(doc_filters).count(), 0)
        # Подтверждение относится к явно выбранному подмножеству, а не ко всем комбинациям.
        explicit = snapshot(documents[0], document=True)
        explicit["employees"] = [
            row for row in explicit["employees"] if row["object_id"] == self.a.pk
        ]
        explicit["employees"][0]["origin"] = "confirmed"
        explicit["employees"][0]["subjects"][0]["origin"] = "confirmed"
        for row in explicit["subjects"]:
            if row["code"] == "ts_hours":
                row["origin"] = "confirmed"
        replace_document_criteria(documents[0], explicit)
        self.assertEqual(
            list(archive_queryset(doc_filters).values_list("pk", flat=True)),
            [documents[0].pk],
        )
        self.assertEqual(
            archive_queryset(
                {**doc_filters, "subject_code": "ts_unpaid_leave"}
            ).count(),
            0,
        )

    def test_catalog_picker_denies_unprivileged_identity(self):
        limited = actor("p2-picker-limited", "view_work")
        privileged = actor("p2-picker-allowed", "view_work", "view_employee")
        url = "/catalogs/card-options/employees/"
        self.client.force_login(limited)
        self.assertEqual(self.client.get(url, {"q": "Synthetic"}).status_code, 403)
        self.client.force_login(privileged)
        response = self.client.get(url, {"q": "Synthetic"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            {row["id"] for row in response.json()["results"]}, {self.a.pk, self.b.pk}
        )

    def test_inline_stale_context_rejected_and_fresh_context_inherited(self):
        user = actor("p2-upload", *REGULAR, "view_employee")
        self.client.force_login(user)
        work = self.work()
        replace_criteria(work, self.payload([(self.a, "ts_hours")]))
        token = context_token(work)
        replace_criteria(work, self.payload([(self.b, "ts_unpaid_leave")]))
        kind = DocumentKind.objects.get(code="memo")
        url = route("work_note", work.pk)

        def upload(value):
            return self.client.post(
                url,
                {
                    "text": "Synthetic P2 note",
                    "context_token": value,
                    "new_documents-document_kind": kind.pk,
                    "new_documents-file": SimpleUploadedFile(
                        "synthetic.txt", b"P2 synthetic"
                    ),
                },
            )

        with TemporaryDirectory() as root, self.settings(MEDIA_ROOT=root):
            self.assertEqual(upload(token).status_code, 409)
            self.assertFalse(Document.objects.exists())
            self.assertFalse(work.entries.exists())
            response = upload(context_token(Work.objects.get(pk=work.pk)))
            self.assertEqual(response.status_code, 302)
            document = Document.objects.get()
            self.assertEqual(document.employee_links.get().employee_id, self.b.pk)
            self.assertEqual(document.employee_links.get().origin, "context")
            self.assertEqual(document.subjects.count(), 2)

    def test_criteria_policy_denial_matrix(self):
        for leaf, codes, kwargs in (
            ("routes_norms", ["route_distance_act", "fuel_norm_act"], {"work": True}),
            ("operational_accounting", ["pl_general", "pl_shift"], {}),
            ("routes_norms", [], {"action": "correct", "work": True}),
            ("routes_norms", [], {"systems": "one_c"}),
            ("timesheet_operations", [], {"discrepancies": ["missing_record"]}),
            ("routes_norms", [], {"personnel_effective_on": "2026-01-01"}),
            ("timesheet_operations", [], {"work": True, "required": True}),
            (
                "timesheet_operations",
                [],
                {"work": True, "required": True, "action": "correct"},
            ),
        ):
            with (
                self.subTest(leaf=leaf, codes=codes, kwargs=kwargs),
                self.assertRaises(ValidationError),
            ):
                validate_criteria(leaf, codes, **kwargs)

    def test_address_payload_denial_matrix(self):
        base = self.payload([(self.a, "ts_hours")])
        for changes in (
            {"period_start": "2026-01-01"},
            {"affiliation_on": "2999-01-01"},
            {"organization_at_id": self.organization.pk},
            {"organization_at_id": -1, "affiliation_on": "2026-01-01"},
            {"object_id": -1},
            {"subjects": [{"code": "ts_hours"}, {"code": "ts_hours"}]},
        ):
            payload = deepcopy(base)
            payload["employees"][0].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ValidationError):
                validate_payload(payload, "timesheet_operations")
        for key, value in (
            ("subject", "invalid"),
            ("systems_origin", None),
            ("address", "invalid"),
            ("mapping", "confirmed"),
        ):
            payload = inherited_criteria(base)
            if key == "subject":
                payload["subjects"][0]["origin"] = value
            elif key == "address":
                payload["employees"][0]["origin"] = value
            elif key == "mapping":
                payload["employees"][0]["subjects"][0]["origin"] = value
            else:
                payload[key] = value
            with self.subTest(key=key), self.assertRaises(ValidationError):
                validate_payload(payload, "timesheet_operations", document=True)

    def test_form_address_validation_and_retention(self):
        user = actor("p2-form", *REGULAR, "view_employee", "view_equipment")
        base = {
            "direction": self.operation.direction_id,
            "operation_kind": self.operation.pk,
            "priority": "normal",
            "card_present": "True",
            "card_action": "correct",
            "card_subjects": ["ts_hours"],
            "card_systems": "one_c",
        }
        address = {"object_id": self.a.pk, "subjects": [{"code": "ts_hours"}]}
        for rows in (
            {"invalid": 1},
            [{"object_id": "1", "subjects": []}],
            [{"object_id": -1, "subjects": []}],
            [{"object_id": self.a.pk, "subjects": [{"code": 1}]}],
            [
                {
                    "object_id": self.a.pk,
                    "subjects": [{"code": "ts_hours", "period_start": "bad"}],
                }
            ],
        ):
            form = WorkForm(
                data={**base, "card_employees": json.dumps(rows)}, user=user
            )
            self.assertFalse(form.is_valid(), (rows, form.errors))
        form = WorkForm(
            data={**base, "card_employees": json.dumps([address])}, user=user
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.card_payload["employees"][0]["object_id"], self.a.pk)
        self.assertIsNone(form.card_payload["employees"][0]["period_start"])
        denied = WorkForm(
            data={**base, "card_employees": json.dumps([address])}, user=self.user
        )
        self.assertFalse(denied.is_valid())
        denied = WorkForm(data=base, user=user)
        self.assertFalse(denied.is_valid())
        self.assertIn("сотрудника", str(denied.errors))
        work = self.work()
        replace_criteria(work, form.card_payload)
        # Без прав на справочник нейтральные правки сохраняют записанный контекст.
        retained = WorkForm(
            data={**base, "description": "Neutral"}, instance=work, user=self.user
        )
        self.assertTrue(retained.is_valid(), retained.errors)
        self.assertEqual(retained.card_payload, snapshot(work))
        changed = WorkForm(
            data={**base, "card_subjects": ["ts_unpaid_leave"]},
            instance=work,
            user=self.user,
        )
        self.assertFalse(changed.is_valid())
        self.assertIn("доступа", str(changed.errors))

    def test_confirmation_widgets_keep_native_validation_and_bootstrap_class(self):
        old = {
            "subjects": [
                {"code": "ts_hours", "origin": "context"},
                {"code": "ts_unpaid_leave", "origin": "context"},
            ],
            "systems_origin": "context",
            "discrepancies_origin": "context",
        }
        for values in (
            {},
            {"card_confirm_subjects": ["ts_hours"], "card_confirm_systems": "on"},
            {
                "card_confirm_subjects": ["ts_hours", "ts_unpaid_leave"],
                "card_confirm_discrepancies": "on",
            },
        ):
            with self.subTest(values=values):
                form = forms.Form(data=values)
                _configure_confirmation_fields(form, old)
                self.assertTrue(form.is_valid(), form.errors)
                for name in (
                    "card_confirm_systems",
                    "card_confirm_discrepancies",
                ):
                    self.assertIn(
                        "form-check-input", form.fields[name].widget.attrs["class"]
                    )
                    self.assertIn('class="form-check-input"', str(form[name]))
                self.assertNotIn("form-check-input", str(form["card_confirm_subjects"]))
                self.assertEqual(
                    form.cleaned_data["card_confirm_subjects"],
                    values.get("card_confirm_subjects", []),
                )
                for name in ("card_confirm_systems", "card_confirm_discrepancies"):
                    self.assertEqual(form.cleaned_data[name], name in values)
        invalid = forms.Form(data={"card_confirm_subjects": ["not-a-subject"]})
        _configure_confirmation_fields(invalid, old)
        self.assertFalse(invalid.is_valid())
        self.assertIn("card_confirm_subjects", invalid.errors)

    def test_native_confirmation_group_widget_attrs_ab(self):
        old = {
            "subjects": [
                {"code": "ts_hours", "origin": "context"},
                {"code": "ts_unpaid_leave", "origin": "context"},
            ],
        }
        for selected in ([], ["ts_hours"], ["ts_hours", "ts_unpaid_leave"], ["bad"]):
            with self.subTest(selected=selected):
                data = {"card_confirm_subjects": selected}
                baseline = forms.Form(data)
                alternative = forms.Form(data)
                for form in (baseline, alternative):
                    _configure_confirmation_fields(form, old)
                name = "card_confirm_subjects"
                alternative.fields[name].widget.attrs["class"] = "form-check-input"
                self.assertEqual(baseline.is_valid(), selected != ["bad"])
                self.assertEqual(baseline.is_valid(), alternative.is_valid())
                self.assertEqual(baseline.errors, alternative.errors)
                self.assertEqual(baseline.cleaned_data, alternative.cleaned_data)
                original = str(baseline[name])
                modified = str(alternative[name])
                self.assertNotIn("form-check-input", original)
                self.assertIn('class="form-check-input"', modified.split(">", 1)[0])
                self.assertEqual(
                    modified.replace(' class="form-check-input"', ""), original
                )

    def test_document_confirmation_requires_explicit_selected_subject(self):
        user = actor("p2-confirm", *REGULAR, "view_employee")
        doc = Document.objects.create(
            direction=self.operation.direction,
            operation_kind=self.operation,
            document_kind=DocumentKind.objects.get(code="memo"),
            registrar=user,
            original_name="test.txt",
            file="originals/p2-confirm",
            sha256="a" * 64,
            size_bytes=1,
        )
        payload = inherited_criteria(self.payload([(self.a, "ts_hours")]))
        replace_document_criteria(doc, payload)
        base = {
            "direction": self.operation.direction_id,
            "operation_kind": self.operation.pk,
            "document_kind": doc.document_kind_id,
            "reason": "Synthetic confirmation",
            "card_present": "True",
            "card_subjects": ["ts_hours"],
            "card_systems": "one_c",
            "card_confirm_subjects": ["ts_hours"],
            "card_confirm_systems": "on",
        }
        addresses = deepcopy(payload["employees"])
        addresses[0]["origin"] = "confirmed"
        addresses[0]["subjects"][0]["origin"] = "confirmed"
        form = DocumentForm(
            data={**base, "card_employees": json.dumps(addresses)},
            instance=doc,
            user=user,
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            form.card_payload["subjects"], [{"code": "ts_hours", "origin": "confirmed"}]
        )
        self.assertEqual(form.card_payload["systems_origin"], "confirmed")
        self.assertEqual(
            form.card_payload["employees"][0]["subjects"][0]["origin"], "confirmed"
        )
        form = DocumentForm(
            data={**base, "card_subjects": ["ts_unpaid_leave"]}, instance=doc, user=user
        )
        self.assertFalse(form.is_valid())

    def test_registry_filter_permission_and_affiliation(self):
        user = actor("p2-filter", *REGULAR, "read_control", "view_employee")
        site = Department.objects.create(name="Synthetic site")
        work = self.work()
        payload = self.payload([(self.a, "ts_hours")])
        payload["employees"][0].update(
            organization_at_id=self.organization.pk,
            department_at_id=site.pk,
            affiliation_on="2026-01-01",
            period_start="2026-12-01",
            period_end="2026-12-02",
        )
        replace_criteria(work, payload)
        data = {
            "scope": "all",
            "status": "all",
            "employee_id": self.a.pk,
            "address_organization": self.organization.pk,
            "address_department": site.pk,
            "period_start": "2026-12-01",
            "period_end": "2026-12-02",
            "systems": "one_c",
            "action": "correct",
        }
        form = WorkFilter(data, user=user)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(
            work_filters(Work.objects.all(), form.cleaned_data, user).count(), 1
        )
        for cls in (WorkFilter, DocumentFilter):
            self.assertFalse(cls({"employee_id": self.a.pk}, user=self.user).is_valid())
            self.assertFalse(cls({"address_department": site.pk}, user=user).is_valid())
        self.client.force_login(user)
        response = self.client.get(
            route("control"),
            {"operation_kind": self.operation.pk, "subject_code": "ts_hours"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["counts"][0][1], 1)
        self.assertIn("subject_code=ts_hours", response.context["counts"][0][2])

    def test_historical_and_related_search_are_not_current_matches(self):
        from activity.history import record
        from activity.models import WorkKind

        user = actor("p2-historical", *REGULAR, "view_employee")
        historical, contradictory, related = self.work(), self.work(), self.work()
        old = self.payload([(self.a, "ts_unpaid_leave")])
        replace_criteria(historical, old)
        old = snapshot(historical)
        replace_criteria(historical, self.payload([(self.b, "ts_unpaid_leave")]))
        record(
            historical,
            user,
            WorkKind.EDITED,
            changes={"card_context_v2": {"before": old, "after": snapshot(historical)}},
        )
        replace_criteria(
            contradictory,
            self.payload([(self.a, "ts_hours"), (self.b, "ts_unpaid_leave")]),
        )
        record(
            contradictory,
            user,
            WorkKind.CREATED,
            changes={
                "card_context_v2": {"before": None, "after": snapshot(contradictory)}
            },
        )
        replace_criteria(related, self.payload([(self.a, None)]))
        filters = {
            "scope": "all",
            "status": "all",
            "employee_id": self.a.pk,
            "subject_code": "ts_unpaid_leave",
            "period_start": "2026-12-01",
            "period_end": "2026-12-02",
        }
        self.assertFalse(work_filters(Work.objects.all(), filters, user).exists())
        for mode, row in (("historical", historical), ("related", related)):
            self.assertEqual(
                list(
                    work_filters(
                        Work.objects.all(), {**filters, "address_mode": mode}, user
                    )
                ),
                [row],
            )
        self.client.force_login(user)
        response = self.client.get(route("work_detail", historical.pk))
        self.assertContains(response, "Synthetic A")
        self.assertContains(response, "Предметный контекст")
        self.client.force_login(actor("p2-history-denied", "view_work"))
        response = self.client.get(route("work_detail", historical.pk))
        self.assertNotContains(response, "Synthetic A")
        self.assertNotContains(response, "Synthetic B")

    def test_address_card_paginates_and_preserves_scope(self):
        user = actor("p2-page", *REGULAR, "view_employee")
        people = [
            Employee.objects.create(
                organization=self.organization,
                personnel_number=f"PAGE-{i:03}",
                full_name=f"Page synthetic {i:03}",
            )
            for i in range(26)
        ]
        work = self.work()
        replace_criteria(
            work, self.payload([(person, "ts_hours") for person in people])
        )
        self.client.force_login(user)
        response = self.client.get(route("work_detail", work.pk))
        self.assertEqual(response.context["employee_page"].paginator.count, 26)
        self.assertContains(response, "Page synthetic 000")
        self.assertNotContains(response, "Page synthetic 025")
        response = self.client.get(route("work_detail", work.pk), {"employee_page": 2})
        self.assertContains(response, "Page synthetic 025")
        self.assertNotContains(response, "Page synthetic 000")

    def test_inline_subset_with_mapping_and_tamper(self):
        user = actor("p2-subset", *REGULAR, "view_employee")
        self.client.force_login(user)
        work = self.work()
        replace_criteria(
            work, self.payload([(self.a, "ts_hours"), (self.b, "ts_unpaid_leave")])
        )
        url = route("work_note", work.pk)

        def upload(code):
            return self.client.post(
                url,
                {
                    "text": "Synthetic note",
                    "context_token": context_token(work),
                    "new_documents-file": SimpleUploadedFile(
                        "synthetic.txt", b"P2 synthetic subset"
                    ),
                    "new_documents-document_kind": DocumentKind.objects.get(
                        code="memo"
                    ).pk,
                    "new_documents-address_subset": json.dumps(
                        {
                            "employees": [{"object_id": self.a.pk, "subjects": [code]}],
                            "equipment": [],
                        }
                    ),
                },
            )

        with TemporaryDirectory() as root, self.settings(MEDIA_ROOT=root):
            self.assertEqual(upload("ts_unpaid_leave").status_code, 200)
            self.assertFalse(Document.objects.exists())
            self.assertEqual(upload("ts_hours").status_code, 302)
        document = Document.objects.get()
        self.assertEqual(document.employee_links.get().employee_id, self.a.pk)
        self.assertEqual(document.employee_links.get().origin, "confirmed")
        self.assertEqual(document.subjects.get(code="ts_hours").origin, "confirmed")
        self.assertEqual(
            document.subjects.get(code="ts_unpaid_leave").origin, "context"
        )
        self.assertEqual(
            archive_queryset(
                {"employee_id": self.a.pk, "subject_code": "ts_hours", "sort": "new"}
            ).count(),
            1,
        )
        self.assertEqual(
            archive_queryset(
                {
                    "employee_id": self.b.pk,
                    "subject_code": "ts_unpaid_leave",
                    "sort": "new",
                }
            ).count(),
            0,
        )

    def test_completion_counts_use_recorded_responsible_not_actor(self):
        from django.utils import timezone

        from activity.history import record
        from activity.models import WorkEntry, WorkKind

        user = actor("p2-control", *REGULAR, "read_control")
        responsible = actor("p2-responsible")
        work = self.work()
        work.assignee = responsible
        work.save()
        record(work, user, WorkKind.COMPLETED)
        record(work, user, WorkKind.COMPLETED)
        work.assignee = user
        work.save()
        WorkEntry.objects.create(work=work, actor=user, kind=WorkKind.COMPLETED)
        self.client.force_login(user)
        day = timezone.localdate().isoformat()
        response = self.client.get(
            route("control"), {"completed_from": day, "completed_to": day}
        )
        self.assertEqual(response.status_code, 200)
        rows = {
            row["name"]: (row["works"], row["events"])
            for row in response.context["completion_rows"]
        }
        self.assertEqual(
            rows, {"p2-responsible": (1, 2), "Неизвестный ответственный": (1, 1)}
        )
        response = self.client.get(
            route("control"),
            {"completed_from": day, "completed_to": day, "assignee": responsible.pk},
        )
        self.assertEqual(response.context["completion_rows"][0]["events"], 2)

    def test_revision_prefills_context_without_confirming_new_original(self):
        user = actor("p2-revision", *REGULAR, "view_employee")
        self.client.force_login(user)
        work = self.work()
        replace_criteria(work, self.payload([(self.a, "ts_hours")]))
        previous = Document.objects.create(
            direction=self.operation.direction,
            operation_kind=self.operation,
            document_kind=DocumentKind.objects.get(code="memo"),
            registrar=user,
            file="originals/synthetic-old",
            original_name="old.txt",
            sha256="0" * 64,
            size_bytes=1,
            period_start="2026-12-01",
            period_end="2026-12-02",
        )
        replace_document_criteria(previous, inherited_criteria(snapshot(work)))
        url = route("document_revision", previous.pk)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.context["form"].initial["card_employees"][0]["object_id"],
            self.a.pk,
        )
        self.assertContains(response, "Synthetic A")
        self.assertContains(response, "2026-12-01")
        with TemporaryDirectory() as root, self.settings(MEDIA_ROOT=root):
            response = self.client.post(
                url,
                {
                    "direction": previous.direction_id,
                    "operation_kind": previous.operation_kind_id,
                    "document_kind": previous.document_kind_id,
                    "period_start": "2026-12-01",
                    "period_end": "2026-12-02",
                    "file": SimpleUploadedFile("new.txt", b"new version"),
                },
            )
        self.assertEqual(response.status_code, 302)
        revision = Document.objects.get(supersedes=previous)
        self.assertEqual(revision.employee_links.get().origin, "context")
        self.assertEqual(previous.employee_links.get().origin, "context")
        self.client.force_login(actor("p2-revision-limited", *REGULAR))
        response = self.client.get(url)
        self.assertNotContains(response, "Synthetic A")

    def test_document_historical_subject_pair_and_unconfirmed_context(self):
        from documents.history import record_correction

        user = actor("p2-doc-historical", *REGULAR, "view_employee")
        work = self.work()
        replace_criteria(
            work, self.payload([(self.a, "ts_hours"), (self.b, "ts_unpaid_leave")])
        )
        doc = Document.objects.create(
            direction=self.operation.direction,
            operation_kind=self.operation,
            document_kind=DocumentKind.objects.get(code="memo"),
            registrar=user,
            file="originals/synthetic-history",
            original_name="synthetic.txt",
            sha256="0" * 64,
            size_bytes=1,
        )
        replace_document_criteria(doc, inherited_criteria(snapshot(work)))
        before = snapshot(doc, document=True)
        replace_criteria(work, self.payload([(self.b, "ts_unpaid_leave")]))
        replace_document_criteria(doc, inherited_criteria(snapshot(work)))
        record_correction(
            doc,
            user,
            "Synthetic",
            {
                "card_context_v2": {
                    "before": before,
                    "after": snapshot(doc, document=True),
                }
            },
        )
        filters = {
            "employee_id": self.a.pk,
            "subject_code": "ts_hours",
            "sort": "new",
            "address_mode": "historical",
        }
        self.assertEqual(list(archive_queryset(filters)), [doc])
        self.assertFalse(
            archive_queryset({**filters, "subject_code": "ts_unpaid_leave"}).exists()
        )
        self.assertFalse(
            archive_queryset({**filters, "address_mode": "related"}).exists()
        )
        self.assertEqual(
            list(
                archive_queryset(
                    {
                        **filters,
                        "employee_id": self.b.pk,
                        "subject_code": "ts_unpaid_leave",
                        "address_mode": "related",
                    }
                )
            ),
            [doc],
        )
        self.client.force_login(user)
        response = self.client.get(route("document_detail", doc.pk))
        self.assertContains(response, "Synthetic A")
        self.client.force_login(actor("p2-doc-history-denied", "view_document"))
        response = self.client.get(route("document_detail", doc.pk))
        self.assertNotContains(response, "Synthetic A")

    def test_attachment_subset_denials_and_stale_token(self):
        user = actor("p2-attachment", *REGULAR, "view_employee")
        self.client.force_login(user)
        work = self.work()
        replace_criteria(work, self.payload([(self.a, "ts_hours")]))
        url = route("attachment_upload", work.pk, "basis")
        kind = DocumentKind.objects.get(code="memo")
        token = context_token(work)

        def upload(subset, context=token):
            return self.client.post(
                url,
                {
                    "file": SimpleUploadedFile("synthetic.txt", b"attachment"),
                    "document_kind": kind.pk,
                    "context_token": context,
                    "address_subset": json.dumps(subset),
                },
            )

        with TemporaryDirectory() as root, self.settings(MEDIA_ROOT=root):
            self.assertEqual(
                upload({"employees": [], "equipment": []}, "stale").status_code, 409
            )
            for invalid in (
                [],
                {"employees": {}, "equipment": []},
                {
                    "employees": [{"object_id": self.b.pk, "subjects": []}],
                    "equipment": [],
                },
            ):
                self.assertEqual(upload(invalid).status_code, 200)
                self.assertFalse(Document.objects.exists())
            self.client.force_login(actor("p2-attachment-limited", *REGULAR))
            self.assertEqual(
                upload({"employees": [], "equipment": []}).status_code, 403
            )
            self.client.force_login(user)
            self.assertEqual(
                upload(
                    {
                        "employees": [{"object_id": self.a.pk, "subjects": []}],
                        "equipment": [],
                    }
                ).status_code,
                302,
            )
            self.assertEqual(
                Document.objects.get().employee_links.get().origin, "confirmed"
            )

    def test_historical_affiliation_and_document_current_filters(self):
        from activity.forms import ControlFilter
        from activity.history import record
        from activity.models import WorkKind
        from catalogs.models import Direction

        user = actor("p2-affiliations", *REGULAR, "view_employee")
        dept = Department.objects.create(name="Synthetic previous division")
        work = self.work()
        payload = self.payload([(self.a, None)])
        payload["employees"][0].update(
            organization_at_id=self.organization.pk,
            department_at_id=dept.pk,
            affiliation_on="2026-12-01",
            period_start="2026-12-01",
            period_end="2026-12-02",
        )
        replace_criteria(work, payload)
        before = snapshot(work)
        replace_criteria(work, self.payload([(self.b, "ts_hours")]))
        record(
            work,
            user,
            WorkKind.EDITED,
            changes={"card_context_v2": {"before": before, "after": snapshot(work)}},
        )
        filters = {
            "scope": "all",
            "status": "all",
            "employee_id": self.a.pk,
            "address_mode": "historical",
            "address_organization": self.organization,
            "address_department": dept,
            "period_start": "2026-12-01",
            "period_end": "2026-12-02",
        }
        self.assertEqual(list(work_filters(Work.objects.all(), filters, user)), [work])
        self.assertFalse(
            work_filters(
                Work.objects.all(), {**filters, "address_mode": "related"}, user
            ).exists()
        )
        self.client.force_login(user)
        response = self.client.get(route("work_detail", work.pk))
        self.assertContains(response, "Synthetic previous division")
        doc = Document.objects.create(
            direction=self.operation.direction,
            operation_kind=self.operation,
            document_kind=DocumentKind.objects.get(code="memo"),
            registrar=user,
            file="originals/metadata",
            original_name="metadata.txt",
            sha256="0" * 64,
            size_bytes=1,
        )
        replace_document_criteria(doc, inherited_criteria(snapshot(work)))
        for system in ("one_c", "both"):
            self.assertEqual(
                archive_queryset(
                    {"subject_code": "ts_hours", "systems": system, "sort": "new"}
                ).count(),
                int(system == "one_c"),
            )
        self.assertFalse(
            archive_queryset(
                {"discrepancy": "duplicate_record", "sort": "new"}
            ).exists()
        )
        self.assertFalse(ControlFilter({"completed_from": "2026-12-01"}).is_valid())
        self.assertFalse(
            ControlFilter(
                {
                    "direction": Direction.objects.exclude(
                        pk=self.operation.direction_id
                    )
                    .first()
                    .pk,
                    "operation_kind": self.operation.pk,
                }
            ).is_valid()
        )

    def test_empty_inline_json_does_not_create_an_upload(self):
        user = actor("p2-empty-inline", *REGULAR, "view_employee")
        self.client.force_login(user)
        work = self.work()
        url = route("work_note", work.pk)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        for empty in ("null", ""):
            response = self.client.post(
                url,
                {
                    "text": "P2 note without attachment",
                    "context_token": context_token(work),
                    "new_documents-address_subset": empty,
                },
            )
            self.assertEqual(response.status_code, 302)
        response = self.client.post(
            url,
            {
                "text": "Invalid subset without a file",
                "new_documents-address_subset": json.dumps(
                    {"employees": [], "equipment": []}
                ),
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(work.entries.count(), 2)
        self.assertFalse(Document.objects.exists())
