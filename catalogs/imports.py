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
        remember(organizations, key, {"name": name, "is_active": True})
        return key

    for row in rows(files["Positions.csv"], "Positions.csv", FILES["Positions.csv"]):
        remember(
            positions,
            guid(row["extId"]),
            {"name": value(row["name"], required=True), "is_active": True},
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
                "is_active": True,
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
                "is_active": True,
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
        "source_units": units,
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
    """Сопоставление по стабильным GUID, включая выпавшие записи."""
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
    absent = {
        key: obj
        for key, obj in linked.items()
        if obj.last_seen_import_id is not None and key not in source
    }
    return targets, absent, records


RELATIONS = {
    "organization": "organizations",
    "department": "departments",
    "position": "positions",
    "parent": "departments",
}

FIELD_LABELS = {
    "name": "Наименование",
    "full_name": "ФИО",
    "personnel_number": "Табельный номер",
    "organization": "Организация",
    "department": "Подразделение",
    "position": "Должность",
    "parent": "Родитель",
    "schedule": "График",
    "code": "Код",
    "type_name": "Вид техники",
    "gov_number": "Госномер",
    "inv_number": "Инвентарный номер",
    "is_active": "Активность",
}


def current_values(obj, fields):
    result = {}
    for field in fields:
        item = getattr(obj, field)
        if field in RELATIONS:
            item = item.external_id if item else None
        result[field] = item
    return result


def display_value(value):
    if isinstance(value, bool):
        return "Активна" if value else "Неактивна"
    return str(value) if value not in (None, "") else "—"


def detail_row(package, identifier, before, after, obj=None):
    values = after or before
    changes = []
    if before and after:
        for field, value in after.items():
            if before[field] == value:
                continue
            old, new = before[field], value
            if field in RELATIONS:
                relation = getattr(obj, field)
                old = f"{relation.name} ({old})" if relation else None
                if new is not None:
                    new = f"{package[RELATIONS[field]][new]['name']} ({new})"
            changes.append(
                {
                    "field": FIELD_LABELS[field],
                    "before": display_value(old),
                    "after": display_value(new),
                }
            )
    number = values.get("personnel_number") or " / ".join(
        v for v in (values.get("gov_number"), values.get("inv_number")) if v
    )
    org = values.get("organization")
    organization = ""
    if org is not None:
        organization = (
            package["organizations"][org]["name"] if after else obj.organization.name
        )
    context = []
    for field in ("department", "position"):
        key = values.get(field)
        if key is not None:
            context.append(
                package[RELATIONS[field]][key]["name"]
                if after
                else getattr(obj, field).name
            )
    return {
        "guid": str(identifier),
        "label": values.get("full_name") or values["name"],
        "number": number,
        "organization": organization,
        "context": " / ".join(context),
        "active": values["is_active"],
        "changes": changes,
    }


def compare(package, name, targets, absent, previous, state):
    source = package[name]
    stats = {
        "new": 0,
        "existing": 0,
        "changed": 0,
        "unchanged": 0,
        "missing": len(absent),
        "dropped": 0,
        "activated": 0,
        "deactivated": 0,
    }
    details = {key: [] for key in ("new", "missing", "restored", "changed")}
    schema = package["source_units"] if name == "departments" else source
    fields = tuple(next(iter(schema.values())))

    def fingerprint(identifier, obj, current):
        state.update(
            json.dumps(
                [name, str(identifier), obj.pk, current, obj.last_seen_import_id],
                default=str,
                sort_keys=True,
            ).encode()
        )

    for identifier, obj in sorted(targets.items(), key=lambda pair: str(pair[0])):
        after = source[identifier]
        if obj.pk is None:
            stats["new"] += 1
            details["new"].append(detail_row(package, identifier, {}, after))
            continue
        before = current_values(obj, fields)
        fingerprint(identifier, obj, before)
        stats["existing"] += 1
        changed = before != after
        stats["changed" if changed else "unchanged"] += 1
        activated = not before["is_active"] and after["is_active"]
        deactivated = before["is_active"] and not after["is_active"]
        stats["activated"] += activated
        stats["deactivated"] += deactivated
        returned = (
            previous is not None
            and obj.last_seen_import_id is not None
            and obj.last_seen_import_id != previous.pk
        )
        if activated or returned or changed:
            kind = "restored" if activated or returned else "changed"
            details[kind].append(detail_row(package, identifier, before, after, obj))
    for identifier, obj in sorted(absent.items(), key=lambda pair: str(pair[0])):
        before = current_values(obj, fields)
        fingerprint(identifier, obj, before)
        dropped = previous is not None and obj.last_seen_import_id == previous.pk
        stats["dropped"] += dropped
        stats["deactivated"] += obj.is_active
        if dropped or obj.is_active:
            row = detail_row(package, identifier, before, {}, obj)
            row["active"] = False
            if obj.is_active:
                row["changes"] = [
                    {"field": "Активность", "before": "Активна", "after": "Неактивна"}
                ]
            details["missing"].append(row)
    return stats, details


def department_source(package):
    """Обновляем используемое дерево и уже известные узлы, если они есть в Units."""
    source = package["source_units"]
    needed = set(package["departments"])
    retained = (
        set(
            Department.objects.filter(last_seen_import__isnull=False)
            .exclude(external_id__isnull=True)
            .values_list("external_id", flat=True)
        )
        & source.keys()
    )
    outside = len(retained - needed)
    for identifier in retained:
        current = identifier
        while current is not None and current not in needed:
            needed.add(current)
            current = source[current]["parent"]
    return {key: source[key] for key in needed}, outside


def confirmation_digest(package, source_date, report):
    """Короткое подтверждение без персональных данных в токене или консоли."""
    return sha256(
        json.dumps(
            [package["hashes"], source_date.isoformat(), report],
            sort_keys=True,
            ensure_ascii=False,
        ).encode()
    ).hexdigest()


def write(model, targets, source, batch, fields):
    new, changed, unchanged = [], [], []
    for identifier, obj in targets.items():
        attrs = source[identifier]
        # Compare physical FK values, not external GUIDs: a manual reference
        # without a GUID is different from an empty reference.
        if obj.pk is not None and not any(
            getattr(obj, name + "_id")
            != (attrs[name].pk if attrs[name] is not None else None)
            if name in RELATIONS
            else getattr(obj, name) != attrs[name]
            for name in fields
        ):
            unchanged.append(obj.pk)
            continue
        for name in fields:
            setattr(obj, name, attrs[name])
        obj.last_seen_import = batch
        (changed if obj.pk else new).append(obj)
    model.objects.bulk_create(new, batch_size=500)
    model.objects.bulk_update(changed, [*fields, "last_seen_import"], batch_size=500)
    for offset in range(0, len(unchanged), 500):
        model.objects.filter(pk__in=unchanged[offset : offset + 500]).update(
            last_seen_import=batch
        )


@transaction.atomic
def accept(package, source_date, *, apply=False, actor=None, expected=None):
    lock_catalogs()
    previous = CatalogImport.objects.first()
    if source_date > timezone.localdate() or (
        previous and source_date < previous.source_date
    ):
        raise ValidationError("Дата выгрузки недопустима.")

    departments, outside = department_source(package)
    package = {**package, "departments": departments}
    report = {"projection": package["projection"], "details": {}}
    sources, absent = {}, {}
    employee_records = []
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
        sources[name], absent[name], records = plan(
            model, package[name], key, name_field=label
        )
        if model is Employee:
            employee_records = records
    organizations = sources["organizations"]
    existing_keys = {
        (obj.organization_id, normalized(obj.personnel_number)): obj
        for obj in employee_records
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

    # Последний принятый пакет и состояние всех затронутых записей,
    # включая выпавшие, входят в проверяемое подтверждение.
    state = sha256(str(previous.pk if previous else None).encode())
    for name, _model, _key, _label in specs:
        report[name], report["details"][name] = compare(
            package, name, sources[name], absent[name], previous, state
        )
    report["departments"]["outside_scope"] = outside
    report["state"] = state.hexdigest()

    if not apply:
        return report
    if not expected or expected != confirmation_digest(package, source_date, report):
        raise ValidationError(
            "Нет актуального подтверждения. Повторите предварительную проверку."
        )

    batch = CatalogImport.objects.create(
        source_date=source_date,
        accepted_by=actor,
        employee_count=len(package["employees"]),
        manifest={"sha256": package["hashes"], "report": report},
    )
    write(
        Organization,
        organizations,
        package["organizations"],
        batch,
        ["name", "is_active"],
    )
    write(
        Position,
        sources["positions"],
        package["positions"],
        batch,
        ["name", "is_active"],
    )
    departments = sources["departments"]
    write(
        Department,
        departments,
        package["departments"],
        batch,
        ["name", "code", "is_active"],
    )
    parent_updates = []
    for identifier, obj in departments.items():
        parent = departments.get(package["departments"][identifier]["parent"])
        if obj.parent_id != (parent.pk if parent is not None else None):
            obj.parent = parent
            parent_updates.append(obj)
    Department.objects.bulk_update(parent_updates, ["parent"], batch_size=500)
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
    for name, model, _key, _label in specs:
        inactive = [obj.pk for obj in absent[name].values() if obj.is_active]
        if inactive:
            model.objects.filter(pk__in=inactive).update(is_active=False)
    return report
