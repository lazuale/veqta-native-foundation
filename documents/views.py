"""Самостоятельный реестр и защищённая выдача оригинала."""

from django.contrib.auth.decorators import login_required
from django.db.models import F
from django.http import FileResponse, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_GET
from django.views.decorators.vary import vary_on_headers

from shared.access import require
from shared.http import fragment, page_context

from .access import can_read_document
from .forms import DocumentFilter
from .models import Document
from .originals import log_original_failure
from .preview import matches_signature, preview_type
from .queries import document_match, document_queryset


@login_required
@require_GET
@vary_on_headers("HX-Request", "HX-History-Restore-Request")
def document_list(request):
    """Архив с фильтрами метаданных и устойчивой сортировкой по ID при равенстве."""
    require(can_read_document(request.user))
    form = DocumentFilter(request.GET)
    qs = document_queryset().order_by("-pk")
    if form.is_valid():
        data = form.cleaned_data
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
    return render(
        request,
        "documents/document_results.html"
        if fragment(request)
        else "documents/document_list.html",
        {
            "form": form,
            "return_url": request.get_full_path(),
            **page_context(request, qs),
        },
    )


@login_required
@require_GET
def document_download(request, pk, preview=False):
    """Выдаёт оригинал после проверки права чтения; inline только для разрешённых форматов."""
    require(can_read_document(request.user))
    doc = get_object_or_404(Document, pk=pk)
    media_type = (
        preview_type(doc.original_name) if preview else "application/octet-stream"
    )
    if media_type is None:
        return HttpResponse(
            "Просмотр этого формата не поддерживается.",
            status=415,
            content_type="text/plain; charset=utf-8",
        )
    try:
        stream = doc.file.open("rb")
    except OSError as error:
        log_original_failure("Open original", error, document_id=doc.pk)
        return HttpResponse(
            "Оригинал недоступен. Обратитесь к администратору.", status=503
        )
    if preview:
        try:
            valid = matches_signature(media_type, stream.read(16))
            stream.seek(0)
        except OSError as error:
            stream.close()
            log_original_failure("Read original preview", error, document_id=doc.pk)
            return HttpResponse("Оригинал недоступен.", status=503)
        if not valid:
            stream.close()
            return HttpResponse(
                "Формат оригинала не подтверждён.",
                status=415,
                content_type="text/plain; charset=utf-8",
            )
    response = FileResponse(
        stream,
        as_attachment=not preview,
        filename=doc.original_name,
        content_type=media_type,
    )
    response["X-Content-Type-Options"] = "nosniff"
    if preview:
        response["Content-Security-Policy"] = (
            "script-src 'none'; base-uri 'none'; frame-ancestors 'none'"
        )
        response["Referrer-Policy"] = "no-referrer"
    response["Cache-Control"] = "private, no-store"
    return response
