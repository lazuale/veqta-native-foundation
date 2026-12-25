"""Самостоятельный реестр и защищённая выдача оригинала."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods
from django.views.decorators.vary import vary_on_headers

from catalogs.card_forms import CARD_FIELDS
from catalogs.card_snapshot import snapshot
from shared.access import require
from shared.changes import changed_values, current_values
from shared.forms import bind_edit_token, initial_values
from shared.http import (
    conflict_response,
    detail_back,
    form_response,
    fragment,
    hx_target,
    page_context,
    preview_response,
)

from .access import can_correct_document, can_read_document
from .criteria import replace_criteria
from .forms import DocumentFilter, DocumentForm, document_name_preview
from .history import record_correction
from .models import Document
from .originals import log_original_failure, register_from_form
from .preview import matches_signature, preview_type
from .queries import archive_queryset, document_queryset


@login_required
@require_GET
@vary_on_headers("HX-Request", "HX-History-Restore-Request")
def document_list(request):
    """Архив с фильтрами метаданных и устойчивой сортировкой по ID при равенстве."""
    require(can_read_document(request.user))
    form = DocumentFilter(request.GET, user=request.user)
    qs = archive_queryset(form.cleaned_data if form.is_valid() else None)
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
        return HttpResponse("Файл недоступен. Обратитесь к администратору.", status=503)
    if preview:
        try:
            valid = matches_signature(media_type, stream.read(16))
            stream.seek(0)
        except OSError as error:
            stream.close()
            log_original_failure("Read original preview", error, document_id=doc.pk)
            return HttpResponse("Файл недоступен.", status=503)
        if not valid:
            stream.close()
            return HttpResponse(
                "Не удалось определить формат файла.",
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


def doc_for_change(request, pk):
    """Проверяет право изменения и принадлежность регистрации либо право коррекции архива."""
    require(request.user.has_perm("documents.change_document"))
    qs = (
        Document.objects.select_for_update()
        if request.method == "POST"
        else Document.objects.all()
    )
    doc = get_object_or_404(qs, pk=pk)
    require(can_correct_document(request.user, doc))
    return doc


def document_saved(request, document):
    """После записи ведёт в разрешённую карточку либо на домашний маршрут."""
    messages.success(request, "Документ зарегистрирован или уточнён.")
    return (
        redirect(
            detail_back(
                request,
                "documents:document_detail",
                "documents:document_list",
                document.pk,
            )
        )
        if can_read_document(request.user)
        else redirect("home")
    )


def document_form_page(request, title, form, *, back, document=None, attach_mode=None):
    if (
        request.method == "GET"
        and request.GET.get("_preview") == "1"
        and hx_target(request) == "name-preview"
    ):
        return preview_response(request, document_name_preview(request.GET, form))
    if request.method == "GET" and hx_target(request) and request.GET.get("_picker"):
        raise Http404
    return form_response(
        request,
        title,
        form,
        back=back,
        document=document,
        attach_mode=attach_mode,
        fields_template="documents/fields.html",
    )


@login_required
@require_http_methods(["GET", "POST"])
def document_create(request, previous_pk=None):
    """Регистрирует самостоятельный оригинал или его новую редакцию."""
    require(request.user.has_perm("documents.add_document"))
    previous = None
    initial = {}
    previous_context = None
    if previous_pk is not None:
        require(can_read_document(request.user))
        previous = get_object_or_404(document_queryset(), pk=previous_pk)
        previous_context = snapshot(previous, document=True)
        # A revision is a new file. Prior statements are suggestions, not proof.
        for collection, permission in (
            ("employees", "catalogs.view_employee"),
            ("equipment", "catalogs.view_equipment"),
        ):
            if not request.user.has_perm(permission):
                previous_context[collection] = []
            for row in previous_context[collection]:
                row["origin"] = "context"
                for item in row["subjects"]:
                    item["origin"] = "context"
        for row in previous_context["subjects"]:
            row["origin"] = "context"
        for key in ("systems", "discrepancies"):
            if previous_context[key]:
                previous_context[key + "_origin"] = "context"
        initial = {
            "direction": previous.direction_id,
            "operation_kind": previous.operation_kind_id,
            "document_kind": previous.document_kind_id,
            "organizations": [x.pk for x in previous.organizations.all()],
            "departments": [x.pk for x in previous.departments.all()],
            "period_start": previous.period_start,
            "period_end": previous.period_end,
        }
    form = DocumentForm(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
        initial=initial,
        user=request.user,
        previous_context=previous_context,
    )
    if request.method == "POST" and form.is_valid():
        doc = register_from_form(form, request.user, previous)
        if doc is not None:
            return document_saved(request, doc)
    back = (
        detail_back(
            request, "documents:document_detail", "documents:document_list", previous.pk
        )
        if previous
        else reverse("documents:document_list")
    )
    return document_form_page(
        request,
        "Новая редакция" if previous else "Зарегистрировать документ",
        form,
        back=back,
        attach_mode="upload",
    )


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def document_edit(request, pk):
    """Меняет реквизиты и записывает разницу; оригинал и прежние события не трогает."""
    doc = doc_for_change(request, pk)
    form = DocumentForm(
        request.POST if request.method == "POST" else None,
        instance=doc,
        user=request.user,
    )
    names = [f for f in form.fields if f != "reason" and f not in CARD_FIELDS]
    back = detail_back(
        request, "documents:document_detail", "documents:document_list", doc.pk
    )
    before = initial_values(form, names)
    before["card_context_v2"] = form.card_before
    if not bind_edit_token(form, doc, before):
        return conflict_response(
            request,
            back=back,
            text="Реквизиты документа изменились. Откройте актуальную карточку.",
        )
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        context = form.card_before
        if form.card_payload != context:
            replace_criteria(saved, form.card_payload)
            context = snapshot(saved, document=True)
        after = current_values(saved, names)
        after["card_context_v2"] = context
        changes = changed_values(before, after)
        if changes:
            record_correction(saved, request.user, form.cleaned_data["reason"], changes)
        return document_saved(request, saved)
    return document_form_page(
        request,
        "Исправить реквизиты",
        form,
        document=doc,
        back=back,
    )
