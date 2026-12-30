"""Репетиция P1 → P2 → P1 только на одноразовой тестовой БД Django."""

from importlib import import_module
from types import SimpleNamespace

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase


class P2MigrationRehearsal(TransactionTestCase):
    p1 = (
        ("activity", "0003_pilot_classification"),
        ("documents", "0003_pilot_classification"),
        ("catalogs", "0007_seed_pilot_classification"),
    )
    p2 = (
        ("activity", "0004_card_criteria"),
        ("documents", "0004_card_criteria"),
        ("catalogs", "0007_seed_pilot_classification"),
    )

    def migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.migrate(list(targets))
        return executor.loader.project_state(list(targets)).apps

    def test_preservation_and_empty_rollback(self):
        old = self.migrate(self.p1)
        try:
            # TransactionTestCase может идти после очистки БД; восстанавливаем начальные данные P1.
            import_module("catalogs.migrations.0007_seed_pilot_classification").seed(
                old, SimpleNamespace(connection=connection)
            )
            user = old.get_model("accounts", "User").objects.create(
                username="p2-upgrade"
            )
            direction = old.get_model("catalogs", "Direction").objects.get(
                code="incidents"
            )
            kind = old.get_model("catalogs", "DocumentKind").objects.first()
            organization = old.get_model("catalogs", "Organization").objects.create(
                name="Synthetic"
            )
            work = old.get_model("activity", "Work").objects.create(
                direction=direction,
                creator=user,
                status="completed",
                description="Legacy P1",
            )
            work.organizations.add(organization)
            document = old.get_model("documents", "Document").objects.create(
                direction=direction,
                document_kind=kind,
                registrar=user,
                number="P1-123",
                file="originals/p1-migration-fixture",
                original_name="synthetic.txt",
                size_bytes=1,
                sha256="a" * 64,
            )
            document.organizations.add(organization)
            old.get_model("activity", "WorkDocument").objects.create(
                work=work,
                document=document,
                purpose="basis",
            )
            old.get_model("activity", "WorkEntry").objects.create(
                work=work,
                actor=user,
                kind="created",
            )
            records = (
                ("activity", "Work"),
                ("activity", "WorkDocument"),
                ("activity", "WorkEntry"),
                ("documents", "Document"),
                ("catalogs", "Direction"),
                ("catalogs", "OperationKind"),
                ("catalogs", "DocumentKind"),
                ("catalogs", "Organization"),
            )
            fields = {
                key: [f.attname for f in old.get_model(*key)._meta.local_fields]
                for key in records
            }

            def read(apps):
                return {
                    key: list(
                        apps.get_model(*key).objects.order_by("pk").values(*fields[key])
                    )
                    for key in records
                }

            previous = read(old)
            upgraded = self.migrate(self.p2)
            self.assertEqual(previous, read(upgraded))
            for key, pk in (
                (("activity", "Work"), work.pk),
                (("documents", "Document"), document.pk),
            ):
                row = upgraded.get_model(*key).objects.get(pk=pk)
                self.assertIsNone(row.systems)
                self.assertEqual(row.discrepancies, [])
                self.assertFalse(row.subjects.exists())
                self.assertFalse(row.employee_links.exists())
                self.assertFalse(row.equipment_links.exists())
                self.assertEqual(
                    list(row.organizations.values_list("pk", flat=True)),
                    [organization.pk],
                )
            self.assertEqual(previous, read(self.migrate(self.p1)))
        finally:
            self.migrate(self.p2)
