from django.db.models import Exists, F, OuterRef, Q

from catalogs.card_queries import filter_card_context
from catalogs.models import Direction, DocumentKind, OperationKind
from catalogs.scope import descendants
from shared.record_numbers import parse_record_number

from .models import (
    Document,
    DocumentEmployee,
    DocumentEntry,
    DocumentEquipment,
    DocumentSubject,
)


def document_queryset():
    """Загружает реквизиты и связи для списка и карточки оригинала."""
    return Document.objects.select_related(
        "registrar", "direction", "document_kind", "operation_kind"
    ).prefetch_related("organizations", "departments")


def document_match(term):
    """Одно условие для архива, селектора и поиска связанных работ."""
    parsed = parse_record_number(term)
    if parsed is not None and parsed[0] is not None:
        kind, pk = parsed
        return Q(pk=pk if kind in ("", "документ") else 0)
    number_match = Q(pk=parsed[1]) if parsed is not None else Q()
    # Проверяем имена справочников один раз в каждом подзапросе, а не
    # соединяем все документы при подсчёте результатов.
    return (
        number_match
        | Q(number__icontains=term)
        | Q(original_name__icontains=term)
        | Q(context_note__icontains=term)
        | Q(
            direction_id__in=Direction.objects.filter(name__icontains=term).values("pk")
        )
        | Q(
            operation_kind_id__in=OperationKind.objects.filter(
                name__icontains=term
            ).values("pk")
        )
        | Q(
            document_kind_id__in=DocumentKind.objects.filter(
                name__icontains=term
            ).values("pk")
        )
        | Q(
            pk__in=Document.organizations.through.objects.filter(
                organization__name__icontains=term
            ).values("document_id")
        )
        | Q(
            pk__in=Document.departments.through.objects.filter(
                department__name__icontains=term
            ).values("document_id")
        )
    )


def document_match_ids(term):
    """Идентичная семантика поиска; один ID на документ."""
    return Document.objects.filter(document_match(term)).order_by().values("pk")


def documents_for_choice():
    """Полный набор допустимых ID для проверки форм; не страница выбора."""
    return (
        Document.objects.select_related("direction", "document_kind", "operation_kind")
        .prefetch_related("organizations", "departments")
        .order_by("-pk")
    )


def document_choice_labels(qs):
    """Display projection only; the form's original queryset keeps validation scope."""
    return (
        qs.select_related(None)
        .select_related("document_kind")
        .only(
            "pk",
            "document_kind__name",
            "number",
            "document_date",
            "period_start",
            "period_end",
            "original_name",
        )
    )


def archive_queryset(data):
    """Фильтр и сортировка реестра; None означает невалидный фильтр."""
    qs = document_queryset().order_by("-pk")
    if data is not None:
        for field in ("direction", "operation_kind", "document_kind", "document_date"):
            if data.get(field):
                qs = qs.filter(**{field: data[field]})
        if data.get("organization"):
            qs = qs.filter(
                Exists(
                    Document.organizations.through.objects.filter(
                        document_id=OuterRef("pk"),
                        organization_id=data["organization"].pk,
                    )
                )
            )
        if data.get("department"):
            qs = qs.filter(
                Exists(
                    Document.departments.through.objects.filter(
                        document_id=OuterRef("pk"),
                        department_id__in=descendants(
                            data["department"].pk,
                            exact=data.get("department_exact", False),
                        ),
                    )
                )
            )
        if data.get("number"):
            qs = qs.filter(number__icontains=data["number"])
        qs = filter_card_context(
            qs,
            data,
            owner="document",
            subject_model=DocumentSubject,
            entry_model=DocumentEntry,
            targets=(("employee", DocumentEmployee), ("equipment", DocumentEquipment)),
            confirmed=True,
        )
        if data.get("q"):
            # Фильтр и текст могут совпасть по разным связям.
            qs = qs.filter(document_match(data["q"]))
        order = {
            "old": ("pk",),
            "date_desc": (F("document_date").desc(nulls_last=True), "-pk"),
            "date_asc": (F("document_date").asc(nulls_last=True), "-pk"),
        }.get(data["sort"], ("-pk",))
        qs = qs.order_by(*order)
    else:
        qs = qs.none()
    return qs
