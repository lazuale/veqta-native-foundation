"""Единственный владелец записи фактической истории оригинала."""

from .models import DocumentEntry, DocumentKindOfEntry


def record_registration(document):
    DocumentEntry.objects.create(
        document=document,
        actor=document.registrar,
        kind=DocumentKindOfEntry.REGISTERED,
    )


def record_correction(document, actor, reason, changes):
    DocumentEntry.objects.create(
        document=document,
        actor=actor,
        kind=DocumentKindOfEntry.CORRECTED,
        text=reason,
        changes=changes,
    )
