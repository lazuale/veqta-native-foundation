from django.db.models import Q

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
