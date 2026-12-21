from django.db.models import F, Q

from .models import Document


def document_queryset():
    """Загружает реквизиты и связи для списка и карточки оригинала."""
    return Document.objects.select_related(
        "registrar", "direction", "document_kind"
    ).prefetch_related("organizations", "sites")


def document_match(term):
    """Поиск только по метаданным, без чтения содержимого файла."""
    return (
        Q(number__icontains=term)
        | Q(original_name__icontains=term)
        | Q(context_note__icontains=term)
        | Q(direction__name__icontains=term)
        | Q(document_kind__name__icontains=term)
        | Q(organizations__name__icontains=term)
        | Q(sites__name__icontains=term)
    )


def documents_for_choice():
    """Полный набор допустимых ID для проверки форм; не страница выбора."""
    return (
        Document.objects.select_related("direction", "document_kind")
        .prefetch_related("organizations", "sites")
        .order_by("-pk")
    )


def archive_queryset(data):
    """Фильтр и сортировка реестра; None означает невалидный фильтр."""
    qs = document_queryset().order_by("-pk")
    if data is not None:
        for field in ("direction", "document_kind", "document_date"):
            if data.get(field):
                qs = qs.filter(**{field: data[field]})
        if data.get("organization"):
            qs = qs.filter(organizations=data["organization"])
        if data.get("site"):
            qs = qs.filter(sites=data["site"])
        if data.get("number"):
            qs = qs.filter(number__icontains=data["number"])
        if data.get("period_start"):
            qs = qs.filter(period_end__gte=data["period_start"])
        if data.get("period_end"):
            qs = qs.filter(period_start__lte=data["period_end"])
        if data.get("q"):
            qs = qs.filter(document_match(data["q"]))
        order = {
            "old": ("pk",),
            "date_desc": (F("document_date").desc(nulls_last=True), "-pk"),
            "date_asc": (F("document_date").asc(nulls_last=True), "-pk"),
        }.get(data["sort"], ("-pk",))
        qs = qs.distinct().order_by(*order)
    else:
        qs = qs.none()
    return qs
