"""Ограниченные коллекции карточек: независимые страницы штатного Paginator."""

from collections import defaultdict

from django.core.paginator import Paginator
from django.db.models import Count, Prefetch, prefetch_related_objects

from documents.models import Document

from .models import WorkEntry

CARD_SIZE = 20


def section_page(request, rows, parameter, back, *, count=None):
    """Сохраняет параметры остальных секций и проверенный возврат в реестр."""
    paginator = Paginator(rows, CARD_SIZE)
    if count is not None:
        paginator.count = count
    page = paginator.get_page(request.GET.get(parameter))

    def url(number):
        params = request.GET.copy()
        params[parameter] = str(number)
        if "return" in params:
            params["return"] = back
        return "?" + params.urlencode()

    page.previous_url = url(page.previous_page_number()) if page.has_previous() else ""
    page.next_url = url(page.next_page_number()) if page.has_next() else ""
    page.links = [
        (number, url(number) if number != paginator.ELLIPSIS else "")
        for number in paginator.get_elided_page_range(
            page.number, on_each_side=1, on_ends=1
        )
    ]
    return page


def attachment_page(request, work, back):
    """Страница уникальных оригиналов, все назначения выбранного оригинала вместе."""
    links = work.attachments.order_by("document_id", "purpose")
    ids = links.order_by("document_id").values_list("document_id", flat=True).distinct()
    page = section_page(request, ids, "attachments_page", back)
    grouped = {}
    for link in (
        links.filter(document_id__in=list(page))
        .select_related("document__document_kind")
        .prefetch_related("document__organizations", "document__departments")
    ):
        row = grouped.setdefault(
            link.document_id, {"document": link.document, "links": []}
        )
        row["links"].append(link)
    page.object_list = list(grouped.values())
    return page


def fact_documents():
    return (
        Document.objects.select_related("document_kind")
        .prefetch_related("organizations", "departments")
        .order_by("pk")
    )


def fact_document_pages(request, entries, back):
    """Ограничивает оригиналы КАЖДОГО видимого факта; одинаковые страницы загружаются пачкой."""
    entries = list(entries)
    if not entries:
        return
    counts = dict(
        WorkEntry.documents.through.objects.filter(
            workentry_id__in=[e.pk for e in entries]
        )
        .values("workentry_id")
        .annotate(total=Count("document_id"))
        .values_list("workentry_id", "total")
    )
    groups = defaultdict(list)
    for entry in entries:
        count = counts.get(entry.pk, 0)
        entry.document_page = section_page(
            request,
            entry.documents.order_by("pk"),
            f"fact_docs_{entry.pk}",
            back,
            count=count,
        )
        if count:
            groups[entry.document_page.number].append(entry)
        else:
            entry.document_page.object_list = []
    for number, group in groups.items():
        offset = (number - 1) * CARD_SIZE
        prefetch_related_objects(
            group,
            Prefetch(
                "documents",
                queryset=fact_documents()[offset : offset + CARD_SIZE],
                to_attr="card_documents",
            ),
        )
        for entry in group:
            entry.document_page.object_list = entry.card_documents
