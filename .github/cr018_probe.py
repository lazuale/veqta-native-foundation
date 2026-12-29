"""Reproducible A/B probe for CR-R01.8 catalog import."""

import csv
import json
import os
import resource
import time
from datetime import date
from hashlib import sha256
from io import StringIO
from contextlib import nullcontext
from uuid import NAMESPACE_URL, uuid5

from django.db import connection
from django.test.utils import CaptureQueriesContext

from catalogs import imports
from catalogs.models import CatalogImport, Department, Employee, Equipment, Organization, Position

ORGANIZATIONS = 5
POSITIONS = 20
DEPARTMENTS = 250
EMPLOYEES = 10000
EQUIPMENT = 5000


def identifier(kind, number):
    return str(uuid5(NAMESPACE_URL, f"veqta-cr-r01:{kind}:{number}"))


def csv_bytes(headers, rows):
    stream = StringIO(newline="")
    writer = csv.writer(stream, delimiter=";", lineterminator="\n")
    writer.writerow(headers)
    writer.writerows(rows)
    return stream.getvalue().encode("utf-8")


def synthetic_files():
    orgs = [identifier("org", i) for i in range(ORGANIZATIONS)]
    positions = [identifier("position", i) for i in range(POSITIONS)]
    departments = [identifier("department", i) for i in range(DEPARTMENTS)]
    files = {
        "Positions.csv": csv_bytes(
            imports.FILES["Positions.csv"],
            [(positions[i], f"Synthetic position {i:02d}") for i in range(POSITIONS)],
        ),
        "Units.csv": csv_bytes(
            imports.FILES["Units.csv"],
            [
                (
                    departments[i],
                    f"{i + 1:04d}",
                    f"Synthetic department {i:04d}",
                    "" if i < 10 else departments[i % 10],
                    "" if i < 10 else orgs[i % ORGANIZATIONS],
                    "" if i < 10 else f"Synthetic organization {i % ORGANIZATIONS}",
                )
                for i in range(DEPARTMENTS)
            ],
        ),
        "Employees.csv": csv_bytes(
            imports.FILES["Employees.csv"],
            [
                (
                    identifier("employee", i),
                    f"{i // ORGANIZATIONS + 1:06d}",
                    f"Synthetic employee {i:05d}",
                    "Shift",
                    positions[i % POSITIONS],
                    departments[i % DEPARTMENTS],
                    orgs[i % ORGANIZATIONS],
                    f"Synthetic organization {i % ORGANIZATIONS}",
                )
                for i in range(EMPLOYEES)
            ],
        ),
        "Equipment.csv": csv_bytes(
            imports.FILES["Equipment.csv"],
            [
                (
                    identifier("equipment", i),
                    f"Synthetic vehicle {i:05d}",
                    "Synthetic type",
                    f"SYN-{i:06d}",
                    f"INV-{i:06d}",
                    departments[i % DEPARTMENTS],
                    orgs[i % ORGANIZATIONS],
                    f"Synthetic organization {i % ORGANIZATIONS}",
                )
                for i in range(EQUIPMENT)
            ],
        ),
    }
    return files


def mixed_files(files):
    """Change, remove and add actual source records; restore old package separately."""
    result = files.copy()

    def amend(filename, manipulate):
        rows = list(csv.reader(StringIO(files[filename].decode()), delimiter=";"))
        result[filename] = csv_bytes(rows[0], manipulate(rows[1:]))

    def people(rows):
        rows[0][2] += " renamed"
        rows[1][5] = ""
        del rows[2]
        new = rows[0].copy()
        new[0], new[1], new[2] = identifier("employee", EMPLOYEES), "999999", "New employee"
        new[5] = identifier("department", DEPARTMENTS + 1)
        return [*rows, new]

    def equipment(rows):
        rows[0][1] += " renamed"
        rows[1][5:8] = ["", "", ""]
        del rows[2]
        new = rows[0].copy()
        new[0], new[1], new[3] = identifier("equipment", EQUIPMENT), "New equipment", "NEW-001"
        return [*rows, new]

    def units(rows):
        rows[10][3] = rows[1][0]
        rows[11][3] = ""
        return [
            *rows,
            [identifier("department", DEPARTMENTS), "9997", "New root", "", "", ""],
            [identifier("department", DEPARTMENTS + 1), "9998", "New child",
             identifier("department", DEPARTMENTS), identifier("org", 0), "Synthetic organization 0"],
        ]

    amend("Employees.csv", people)
    amend("Equipment.csv", equipment)
    amend("Units.csv", units)
    return result


def seed_manual_refs():
    department = Department.objects.create(name="Manual department without GUID")
    organization = Organization.objects.create(name="Manual organization without GUID")
    Department.objects.filter(external_id=identifier("department", 0)).update(parent=department)
    Employee.objects.filter(employee_guid=identifier("employee", 1)).update(department=department)
    # Keep active=False to satisfy the native assignment constraint.
    Equipment.objects.filter(external_id=identifier("equipment", 1)).update(
        department=department, organization=organization, is_active=False
    )


def digest(value):
    return sha256(json.dumps(value, default=str, sort_keys=True).encode("utf-8")).hexdigest()


def apply_once(package):
    source_date = date.fromisoformat(os.environ["CR_R01_SOURCE_DATE"])
    preview = imports.accept(package, source_date)
    return imports.accept(
        package,
        source_date,
        apply=True,
        expected=imports.confirmation_digest(package, source_date, preview),
    )


action = os.environ["CR_R01_ACTION"]
variant = os.environ["CR_R01_VARIANT"]
source_date = date.fromisoformat(os.environ["CR_R01_SOURCE_DATE"])
files = synthetic_files()

if action == "prepare":
    package = imports.parse_files(files)
    report = apply_once(package)
    print(
        json.dumps(
            {
                "event": "prepared",
                "variant": variant,
                "database": connection.settings_dict["NAME"],
                "employees": EMPLOYEES,
                "equipment": EQUIPMENT,
                "departments": DEPARTMENTS,
                "organizations": ORGANIZATIONS,
                "report": {key: report[key] for key in ("employees", "equipment")},
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
elif action in ("mixed", "manual"):
    if action == "manual":
        seed_manual_refs()
    report = apply_once(imports.parse_files(mixed_files(files)))
    print(json.dumps({"event": action, "variant": variant,
                      "revision": os.environ["CR_R01_REVISION"],
                      "report_sha256": digest(report)}, sort_keys=True))
elif action == "restore":
    report = apply_once(imports.parse_files(files))
    print(json.dumps({"event": "restore", "variant": variant,
                      "revision": os.environ["CR_R01_REVISION"],
                      "report_sha256": digest(report)}, sort_keys=True))
elif action in ("measure", "plain"):
    started_wall = time.perf_counter_ns()
    started_cpu = time.process_time_ns()
    with (CaptureQueriesContext(connection) if action == "measure" else nullcontext()) as captured:
        package = imports.parse_files(files)
        report = apply_once(package)
    cpu_ns = time.process_time_ns() - started_cpu
    wall_ns = time.perf_counter_ns() - started_wall
    statements = [item["sql"] for item in captured.captured_queries] if captured else []
    counts = {"select": 0, "insert": 0, "update": 0, "delete": 0, "other": 0}
    for statement in statements:
        first = statement.lstrip().split(None, 1)
        operation = first[0].lower() if first else "other"
        counts[operation if operation in counts else "other"] += 1
    print(
        json.dumps(
            {
                "event": action,
                "report_sha256": digest(report),
                "commit_count": sum(s.strip().upper() == "COMMIT" for s in statements),
                "variant": variant,
                "round": int(os.environ["CR_R01_ROUND"]),
                "revision": os.environ["CR_R01_REVISION"],
                "database": connection.settings_dict["NAME"],
                "wall_ms": round(wall_ns / 1_000_000, 3),
                "cpu_ms": round(cpu_ns / 1_000_000, 3),
                "rss_peak_kib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                "sql_count": len(statements),
                "sql_bytes": sum(
                    len(statement.encode("utf-8")) for statement in statements
                ),
                "sql_operations": counts,
                "employees": EMPLOYEES,
                "equipment": EQUIPMENT,
                "report_unchanged": report["employees"]["unchanged"],
            },
            sort_keys=True,
        )
    )
elif action == "verify":
    tables = {}
    for name, model in (
        ("organizations", Organization),
        ("positions", Position),
        ("departments", Department),
        ("employees", Employee),
        ("equipment", Equipment),
        ("imports", CatalogImport),
    ):
        fields = [
            field.attname for field in model._meta.concrete_fields
            if field.name != "accepted_at"
        ]
        tables[name] = list(model.objects.order_by("pk").values_list(*fields))
    snapshots = {
        name: {
            "count": len(rows),
            "sha256": sha256(
                json.dumps(rows, default=str, sort_keys=True).encode("utf-8")
            ).hexdigest(),
        }
        for name, rows in tables.items()
    }
    print(
        json.dumps(
            {
                "event": "state_verification",
                "variant": variant,
                "revision": os.environ["CR_R01_REVISION"],
                "database": connection.settings_dict["NAME"],
                "snapshots": snapshots,
            },
            sort_keys=True,
        )
    )
else:
    raise RuntimeError(f"Unknown CR_R01_ACTION: {action}")
