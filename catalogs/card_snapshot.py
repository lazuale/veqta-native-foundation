"""Canonical serialization of typed card address relations."""

from shared.changes import canonical_value

ADDRESS_FIELDS = (
    "organization_at_id",
    "department_at_id",
    "affiliation_on",
    "period_start",
    "period_end",
)
PERIOD_FIELDS = ("period_start", "period_end")


def scalar_values(row, keys):
    return {key: canonical_value(getattr(row, key)) for key in keys}


def address_snapshot(rows, target, *, document=False):
    """Preserve explicit mappings, never infer them from a card subject set."""
    object_field = target + "_id"
    address_fields = (*ADDRESS_FIELDS, "origin") if document else ADDRESS_FIELDS
    mapping_fields = (*PERIOD_FIELDS, "origin") if document else PERIOD_FIELDS
    mapping_code = "subject_links__subject__code"
    fields = (
        object_field,
        *address_fields,
        mapping_code,
        *(f"subject_links__{field}" for field in mapping_fields),
    )
    # A left join keeps addresses without a mapping. Only the canonical snapshot
    # columns are transferred; no intermediate ORM model graphs are hydrated.
    result = {}
    for row in rows.order_by(object_field).values(*fields):
        object_id = row[object_field]
        if object_id not in result:
            result[object_id] = {
                "object_id": object_id,
                **{field: canonical_value(row[field]) for field in address_fields},
                "subjects": [],
            }
        if row[mapping_code] is not None:
            result[object_id]["subjects"].append(
                {
                    "code": row[mapping_code],
                    **{
                        field: canonical_value(row[f"subject_links__{field}"])
                        for field in mapping_fields
                    },
                }
            )
    for entry in result.values():
        entry["subjects"].sort(key=lambda item: item["code"])
    return list(result.values())


def snapshot(owner, *, document=False):
    subject_fields = ("code", "origin") if document else ("code",)
    scalar_fields = (
        ("systems", "discrepancies", "systems_origin", "discrepancies_origin")
        if document
        else ("action", "systems", "discrepancies", "personnel_effective_on")
    )
    return {
        **scalar_values(owner, scalar_fields),
        "subjects": [
            scalar_values(row, subject_fields)
            for row in owner.subjects.order_by("code")
        ],
        "employees": address_snapshot(
            owner.employee_links, "employee", document=document
        ),
        "equipment": address_snapshot(
            owner.equipment_links, "equipment", document=document
        ),
    }


def normalize_payload(payload):
    """Canonical comparison without pretending that missing dates are known."""
    from copy import deepcopy

    result = deepcopy(payload)
    result["discrepancies"] = sorted(result["discrepancies"])
    result["subjects"] = sorted(result["subjects"], key=lambda row: row["code"])
    for collection in ("employees", "equipment"):
        for row in result[collection]:
            for field in ADDRESS_FIELDS:
                row.setdefault(field, None)
            for item in row["subjects"]:
                for field in PERIOD_FIELDS:
                    item.setdefault(field, None)
            row["subjects"].sort(key=lambda item: item["code"])
        result[collection].sort(key=lambda row: row["object_id"])
    return result
