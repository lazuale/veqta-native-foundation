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
    result = []
    for link in rows.order_by(target + "_id").prefetch_related(
        "subject_links__subject"
    ):
        entry = {
            "object_id": getattr(link, target + "_id"),
            **scalar_values(link, ADDRESS_FIELDS),
        }
        if document:
            entry["origin"] = link.origin
        entry["subjects"] = []
        for mapping in sorted(
            link.subject_links.all(), key=lambda item: item.subject.code
        ):
            item = {
                "code": mapping.subject.code,
                **scalar_values(mapping, PERIOD_FIELDS),
            }
            if document:
                item["origin"] = mapping.origin
            entry["subjects"].append(item)
        result.append(entry)
    return result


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


def normalize_payload(payload, *, document=False):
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
