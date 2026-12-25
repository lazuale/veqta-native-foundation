from django.db.models import Exists, F, OuterRef, Q

from catalogs.card_queries import address_match, historical_address, related_address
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


def document_scalar_match(term):
    """Поиск по реквизитам, не размножающим строки оригинала."""
    parsed = parse_record_number(term)
    number_match = Q(pk=parsed[1]) if parsed is not None else Q()
    return (
        number_match
        | Q(number__icontains=term)
        | Q(original_name__icontains=term)
        | Q(context_note__icontains=term)
        | Q(direction__name__icontains=term)
        | Q(operation_kind__name__icontains=term)
        | Q(document_kind__name__icontains=term)
    )


def document_match(term):
    """Поиск по реквизитам и независимым связям без размножения строк."""
    parsed = parse_record_number(term)
    if parsed is not None and parsed[0] is not None:
        kind, pk = parsed
        return Q(pk=pk if kind in ("", "документ") else 0)
    organizations = Document.organizations.through.objects.filter(
        document_id=OuterRef("pk"), organization__name__icontains=term
    )
    departments = Document.departments.through.objects.filter(
        document_id=OuterRef("pk"), department__name__icontains=term
    )
    return (
        document_scalar_match(term) | Q(Exists(organizations)) | Q(Exists(departments))
    )


def document_match_ids(term):
    """Множество ID для поиска связанных работ, без JOIN двух коллекций."""
    parsed = parse_record_number(term)
    if parsed is not None and parsed[0] is not None:
        return Document.objects.filter(document_match(term)).order_by().values("pk")
    scalar_ids = (
        Document.objects.filter(document_scalar_match(term)).order_by().values("pk")
    )
    organization_ids = (
        Document.organizations.through.objects.filter(
            organization__name__icontains=term
        )
        .order_by()
        .values("document_id")
    )
    department_ids = (
        Document.departments.through.objects.filter(department__name__icontains=term)
        .order_by()
        .values("document_id")
    )
    return scalar_ids.union(organization_ids, department_ids, all=True)


def documents_for_choice():
    """Полный набор допустимых ID для проверки форм; не страница выбора."""
    return (
        Document.objects.select_related("direction", "document_kind", "operation_kind")
        .prefetch_related("organizations", "departments")
        .order_by("-pk")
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
        subject = data.get("subject_code")
        addressed = False
        for target, model in (
            ("employee", DocumentEmployee),
            ("equipment", DocumentEquipment),
        ):
            if data.get(target + "_id"):
                addressed = True
                mode = data.get("address_mode")
                kwargs = {
                    "object_id": data[target + "_id"],
                    "subject": subject,
                    "start": data.get("period_start"),
                    "end": data.get("period_end"),
                    "organization": getattr(
                        data.get("address_organization"), "pk", None
                    ),
                    "department": getattr(data.get("address_department"), "pk", None),
                }
                if mode == "historical":
                    qs = qs.filter(
                        historical_address(DocumentEntry, "document", target, **kwargs)
                    )
                else:
                    matcher = related_address if mode == "related" else address_match
                    qs = qs.filter(
                        matcher(model, "document", target, confirmed=True, **kwargs)
                    )
                    if mode == "related" and subject:
                        qs = qs.filter(
                            Exists(
                                DocumentSubject.objects.filter(
                                    document_id=OuterRef("pk"), code=subject
                                )
                            )
                        )
        if subject and not addressed:
            qs = qs.filter(
                Exists(
                    DocumentSubject.objects.filter(
                        document_id=OuterRef("pk"), code=subject
                    )
                )
            )
        if data.get("systems"):
            values = (
                [data["systems"], "both"] if data["systems"] != "both" else ["both"]
            )
            qs = qs.filter(systems__in=values)
        if data.get("discrepancy"):
            qs = qs.filter(discrepancies__contains=[data["discrepancy"]])
        if not addressed and data.get("period_start"):
            qs = qs.filter(period_end__gte=data["period_start"])
        if not addressed and data.get("period_end"):
            qs = qs.filter(period_start__lte=data["period_end"])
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
