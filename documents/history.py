"""Единственный владелец записи фактической истории оригинала."""

from shared.changes import current_values

from .models import DocumentEntry, DocumentKindOfEntry


def record_registration(document):
    DocumentEntry.objects.create(
        document=document,
        actor=document.registrar,
        kind=DocumentKindOfEntry.REGISTERED,
        changes={
            name: {"before": None, "after": value}
            for name, value in current_values(
                document,
                (
                    "direction",
                    "operation_kind",
                    "context_origin",
                    "organizations",
                    "departments",
                    "period_start",
                    "period_end",
                ),
            ).items()
        },
    )


def record_correction(document, actor, reason, changes):
    DocumentEntry.objects.create(
        document=document,
        actor=actor,
        kind=DocumentKindOfEntry.CORRECTED,
        text=reason,
        changes=changes,
    )
