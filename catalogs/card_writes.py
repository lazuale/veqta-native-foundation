"""Batch construction of typed card links inside the caller's owner transaction."""

from .card_snapshot import ADDRESS_FIELDS, PERIOD_FIELDS


def create_addresses(
    owner, rows, link_model, mapping_model, target, subjects, *, document=False
):
    owner_field = "document" if document else "work"
    address_fields = (*ADDRESS_FIELDS, "origin") if document else ADDRESS_FIELDS
    mapping_fields = (*PERIOD_FIELDS, "origin") if document else PERIOD_FIELDS
    links = link_model.objects.bulk_create(
        [
            link_model(
                **{owner_field: owner, target + "_id": row["object_id"]},
                **{key: row.get(key) for key in address_fields},
            )
            for row in rows
        ]
    )
    mapping_model.objects.bulk_create(
        [
            mapping_model(
                link=link,
                subject=subjects[item["code"]],
                **{key: item.get(key) for key in mapping_fields},
            )
            for row, link in zip(rows, links, strict=True)
            for item in row["subjects"]
        ]
    )
