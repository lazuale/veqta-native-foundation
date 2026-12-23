"""Единый приём комплекта 1С. До подтверждения — только чтение."""

import csv
import json
from collections import defaultdict
from hashlib import sha256
from io import StringIO
from pathlib import Path
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.utils import timezone

from .models import (
    CatalogImport,
    Department,
    Employee,
    Equipment,
    Organization,
    Position,
)

FILES = {
    "Positions.csv": ("extId", "name"),
    "Units.csv": ("extId", "code", "name", "parentExtId", "orgExtId", "orgName"),
    "Employees.csv": (
        "extId",
        "tabNumber",
        "name",
        "schedule",
        "positionExtId",
        "unitExtId",
        "orgExtId",
        "orgName",
    ),
    "Equipment.csv": (
        "extId",
        "name",
        "type",
        "govNumber",
        "invNumber",
        "unitExtId",
        "orgExtId",
        "orgName",
    ),
}
MAX_FILE_BYTES = 32 * 1024 * 1024


def lock_catalogs():
    # Общая блокировка импорта и ручных форм. Работает и при пустых таблицах.
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [2026122204])


def normalized(value):
    return " ".join(value.casefold().split())


def missing(value):
    return normalized(value) in {
        "",
        "null",
        "-",
        "—",
        "00000000-0000-0000-0000-000000000000",
    }


def guid(value, *, optional=False):
    if optional and missing(value):
        return None
    try:
        identifier = UUID(value)
    except ValueError as exc:
        raise ValidationError("Некорректный GUID в выгрузке 1С.") from exc
    if not identifier.int:
        raise ValidationError("Нулевой GUID недопустим.")
    return identifier


def value(raw, maximum=255, *, required=False):
    result = "" if missing(raw) else raw.strip()
    if len(result) > maximum or (required and not result):
        raise ValidationError("Некорректный реквизит справочника.")
    return result


def rows(raw, filename, required):
    if not raw or len(raw) > MAX_FILE_BYTES:
        raise ValidationError(f"{filename}: недопустимый размер файла.")
    reader = csv.DictReader(
        StringIO(raw.decode("utf-8-sig"), newline=""),
        delimiter=";",
        strict=True,
    )
    headers = reader.fieldnames or []
    if not set(required) <= set(headers) or len(headers) != len(set(headers)):
        raise ValidationError(f"{filename}: неверные колонки.")
    for number, row in enumerate(reader, 2):
        if None in row or any(v is None for v in row.values()):
            raise ValidationError(
                f"{filename}: неверное число колонок в строке {number}."
            )
        selected = {key: row[key].strip() for key in required}
        if any("\x00" in v for v in selected.values()):
            raise ValidationError(f"{filename}: недопустимый символ в строке {number}.")
        yield selected


def remember(mapping, key, item):
    if key in mapping and mapping[key] != item:
        raise ValidationError("Выгрузка содержит конфликтующие идентификаторы.")
    mapping[key] = item


def validate_hierarchy(units):
    # Проверка всего графа, включая самоссылки, без рекурсии.
    done = set()
    for identifier in units:
        path = set()
        current = identifier
        while current is not None and current not in done:
            if current in path or current not in units:
                raise ValidationError("Некорректная иерархия подразделений.")
            path.add(current)
            current = units[current]["parent"]
        done.update(path)


def parse(directory):
    return parse_files({name: (Path(directory) / name).read_bytes() for name in FILES})


def parse_files(files):
    if set(files) != set(FILES):
        raise ValidationError("Требуется комплект из четырёх CSV.")
    manifest = {name: sha256(raw).hexdigest() for name, raw in files.items()}
    organizations, positions, units, employees, equipment = {}, {}, {}, {}, {}

    def organization(row, *, optional=False):
        identifier = guid(row["orgExtId"], optional=optional)
        name = value(row["orgName"], required=identifier is not None)
        if identifier is None:
            if name:
                raise ValidationError("Организация указана без GUID.")
            return None
        key = str(identifier)
        remember(organizations, key, {"name": name})
        return key

    for row in rows(files["Positions.csv"], "Positions.csv", FILES["Positions.csv"]):
        remember(
            positions, guid(row["extId"]), {"name": value(row["name"], required=True)}
        )
    for row in rows(files["Units.csv"], "Units.csv", FILES["Units.csv"]):
        identifier = guid(row["extId"])
        remember(
            units,
            identifier,
            {
                "name": value(row["name"], required=True),
                "code": value(row["code"], 64),
                "parent": guid(row["parentExtId"], optional=True),
            },
        )
    validate_hierarchy(units)

    def unit(row):
        identifier = guid(row["unitExtId"], optional=True)
        if identifier is not None and identifier not in units:
            raise ValidationError("Подразделение отсутствует в комплекте.")
        return identifier

    numbers = {}
    for row in rows(files["Employees.csv"], "Employees.csv", FILES["Employees.csv"]):
        identifier = guid(row["extId"])
        org = organization(row)
        number = value(row["tabNumber"], 64, required=True)
        position = guid(row["positionExtId"])
        department = unit(row)
        if position not in positions:
            raise ValidationError("Должность отсутствует в комплекте.")
        remember(numbers, (org, normalized(number)), identifier)
        remember(
            employees,
            identifier,
            {
                "full_name": value(row["name"], required=True),
                "personnel_number": number,
                "organization": org,
                "department": department,
                "position": position,
                "schedule": value(row["schedule"]),
            },
        )
    for row in rows(files["Equipment.csv"], "Equipment.csv", FILES["Equipment.csv"]):
        org = organization(row, optional=True)
        department = unit(row)
        if (org is None) != (department is None):
            raise ValidationError("У техники неполное закрепление.")
        remember(
            equipment,
            guid(row["extId"]),
            {
                "name": value(row["name"], required=True),
                "type_name": value(row["type"]),
                "gov_number": value(row["govNumber"], 64),
                "inv_number": value(row["invNumber"], 64),
                "organization": org,
                "department": department,
                "is_active": org is not None,
            },
        )
    if not all((organizations, positions, units, employees, equipment)):
        raise ValidationError("Пустой справочник в комплекте 1С.")
    objects = [*employees.values(), *equipment.values()]
    used = {row["department"] for row in objects if row["department"]}
    required = set(used)
    for identifier in used:
        parent = units[identifier]["parent"]
        while parent is not None and parent not in required:
            required.add(parent)
            parent = units[parent]["parent"]
    pairs = {
        (row["organization"], row["department"])
        for row in objects
        if row["organization"] and row["department"]
    }
    return {
        "organizations": organizations,
        "positions": positions,
        "departments": {key: row for key, row in units.items() if key in required},
        "source_units": set(units),
        "projection": {
            "source_departments": len(units),
            "direct_departments": len(used),
            "parent_only": len(required - used),
            "excluded_departments": len(units) - len(required),
            "organization_department_pairs": len(pairs),
        },
        "employees": employees,
        "equipment": equipment,
        "hashes": manifest,
    }


def plan(model, source, key_field, *, name_field="name"):
    """Один план сопоставления для предпросмотра и принятия."""
    query = model.objects.all()
    if model is Employee:
        query = query.select_related("organization", "department", "position")
    elif model is Equipment:
        query = query.select_related("organization", "department")
    elif model is Department:
        query = query.select_related("parent")
    records = list(query)
    linked = {getattr(r, key_field): r for r in records if getattr(r, key_field)}
    manual = defaultdict(list)
    for record in records:
        if not getattr(record, key_field):
            manual[normalized(getattr(record, name_field))].append(record)
    targets = {}
    for identifier, fields in source.items():
        existing = linked.get(identifier)
        if existing is None:
            # Ручные записи не связываются автоматически только по имени.
            candidates = manual[normalized(fields[name_field])]
            if candidates and model is not Employee:
                raise ValidationError(
                    "Есть ручная запись с совпадающим именем. Сопоставьте GUID вручную."
                )
            existing = model(**{key_field: identifier})
        targets[identifier] = existing
    return targets, {
        "new": sum(obj.pk is None for obj in targets.values()),
        "existing": sum(obj.pk is not None for obj in targets.values()),
        "missing": sum(
            obj.last_seen_import_id is not None and key not in source
            for key, obj in linked.items()
        ),
    }


def write(model, targets, source, batch, fields):
    new, existing = [], []
    for identifier, obj in targets.items():
        attrs = source[identifier]
        for name in fields:
            setattr(obj, name, attrs[name])
        obj.last_seen_import = batch
        (existing if obj.pk else new).append(obj)
    model.objects.bulk_create(new, batch_size=500)
    model.objects.bulk_update(existing, [*fields, "last_seen_import"], batch_size=500)


@transaction.atomic
def accept(package, source_date, *, apply=False, actor=None, expected=None):
    lock_catalogs()
    previous = CatalogImport.objects.first()
    if source_date > timezone.localdate() or (
        previous and source_date < previous.source_date
    ):
        raise ValidationError("Дата выгрузки недопустима.")

    report = {"projection": package["projection"]}
    sources = {}
    specs = (
        ("organizations", Organization, "external_id", "name"),
        ("positions", Position, "external_id", "name"),
        ("departments", Department, "external_id", "name"),
        ("employees", Employee, "employee_guid", "full_name"),
        ("equipment", Equipment, "external_id", "name"),
    )
    # Employee: ключ организации + табельный — дополнительный конфликтный ключ.
    # Сопоставление вручную производится присвоением проверенного GUID в Admin.
    for name, model, key, label in specs:
        sources[name], report[name] = plan(model, package[name], key, name_field=label)
        if name == "departments":
            outside = model.objects.filter(
                external_id__in=package["source_units"] - package["departments"].keys(),
                last_seen_import__isnull=False,
            ).count()
            report[name]["outside_scope"] = outside
            report[name]["missing"] -= outside
    organizations = sources["organizations"]
    existing_keys = {
        (obj.organization_id, normalized(obj.personnel_number)): obj
        for obj in Employee.objects.all()
    }
    for identifier, row in package["employees"].items():
        obj = sources["employees"][identifier]
        org = organizations[row["organization"]]
        if obj.pk and obj.organization_id != org.pk:
            raise ValidationError(
                "Изменилась организация сотрудника. Требуется ручная сверка."
            )
        other = existing_keys.get((org.pk, normalized(row["personnel_number"])))
        if other and other.pk != obj.pk:
            raise ValidationError(
                "Табельный номер связан с другой записью. Проверьте идентичность."
            )

    # Сравнение по исходным идентификаторам, а не переводам названий.
    state = sha256()
    for name, _model, _key, _label in specs:
        changed = 0
        for identifier, obj in sources[name].items():
            if not obj.pk:
                continue
            fields = package[name][identifier]
            current = {}
            for field in fields:
                item = getattr(obj, field)
                if field in ("organization", "department", "position", "parent"):
                    item = item.external_id if item else None
                current[field] = item
            changed += current != fields
            state.update(
                json.dumps(
                    [
                        name,
                        str(identifier),
                        obj.pk,
                        current,
                        obj.is_active,
                        obj.last_seen_import_id,
                    ],
                    default=str,
                    sort_keys=True,
                ).encode()
            )
        report[name]["changed"] = changed
        report[name]["unchanged"] = report[name]["existing"] - changed
    report["equipment"]["activated"] = sum(
        obj.pk is not None
        and not obj.is_active
        and package["equipment"][key]["is_active"]
        for key, obj in sources["equipment"].items()
    )
    report["equipment"]["deactivated"] = sum(
        obj.pk is not None
        and obj.is_active
        and not package["equipment"][key]["is_active"]
        for key, obj in sources["equipment"].items()
    )
    report["state"] = state.hexdigest()

    # Подтверждение привязано к проверенному пакету и итогам.
    if expected is not None and expected != report:
        raise ValidationError(
            "Справочники изменились. Повторите предварительную проверку."
        )
    if not apply:
        return report

    batch = CatalogImport.objects.create(
        source_date=source_date,
        accepted_by=actor,
        employee_count=len(package["employees"]),
        manifest={"sha256": package["hashes"], "report": report},
    )
    write(Organization, organizations, package["organizations"], batch, ["name"])
    write(Position, sources["positions"], package["positions"], batch, ["name"])
    departments = sources["departments"]
    write(Department, departments, package["departments"], batch, ["name", "code"])
    for identifier, obj in departments.items():
        obj.parent = departments.get(package["departments"][identifier]["parent"])
    Department.objects.bulk_update(
        list(departments.values()), ["parent"], batch_size=500
    )
    for name, model in (("employees", Employee), ("equipment", Equipment)):
        values = {}
        for identifier, source in package[name].items():
            row = source.copy()
            row["organization"] = organizations.get(row["organization"])
            row["department"] = departments.get(row["department"])
            if name == "employees":
                row["position"] = sources["positions"][row["position"]]
            values[identifier] = row
        fields = list(next(iter(values.values())))
        write(model, sources[name], values, batch, fields)
    return report
