"""Связи работ с оригиналами и загрузка в контексте работы."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import DatabaseError, transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_http_methods

from documents import originals
from documents.access import can_read_document
from documents.forms import ContextOriginalForm
from documents.originals import log_original_failure
from shared.access import require
from shared.http import action_shell, atomic_post, detail_back

from .access import can_manage
from .forms import AttachmentForm, CorrectEntryForm
from .history import record
from .models import Purpose, Work, WorkDocument, WorkKind
from .originals import (
    bind_context_token,
    checked_document_context,
    document_context,
    link_originals,
    subset_context,
)
from .queries import work_queryset
from .view_helpers import (
    conflict,
    form_page,
    form_submitted,
    work_back,
    work_for_change,
    work_saved,
)


@login_required
@require_http_methods(["GET", "POST"])
def attachment_upload(request, work_pk, purpose):
    """Регистрация оригинала и последующая привязка к работе."""
    require(request.user.has_perm("documents.add_document"))
    require(
        request.user.has_perm("activity.change_work")
        and can_read_document(request.user)
    )
    if purpose not in {Purpose.BASIS, Purpose.MATERIAL}:
        raise Http404
    work = get_object_or_404(work_queryset(), pk=work_pk)

    def context_for(row, *, payload=None):
        return {
            "direction": row.direction,
            "operation_kind": row.operation_kind,
            "organizations": list(row.organizations.all()),
            "departments": list(row.departments.all()),
            "period_start": row.period_start,
            "period_end": row.period_end,
            "card_context_v2": document_context(row) if payload is None else payload,
        }

    form = ContextOriginalForm(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
    )
    form.inherited_context = context_for(work)
    bind_context_token(
        form, work, request.user, payload=form.inherited_context["card_context_v2"]
    )
    if request.method == "POST" and form.is_valid():
        prepared = None
        publishing = False
        try:
            prepared = originals.prepare_original(form, request.user)
            with transaction.atomic():
                work = get_object_or_404(Work.objects.select_for_update(), pk=work_pk)
                payload = checked_document_context(form, work)
                if payload is None:
                    return conflict(
                        request,
                        work,
                        "Контекст работы изменился. Откройте актуальную карточку.",
                    )
                context = context_for(work, payload=payload)
                context["card_context_v2"] = subset_context(
                    context["card_context_v2"],
                    form.cleaned_data.get("address_subset"),
                    request.user,
                )
                publishing = True
                doc = originals.register_original(
                    form, prepared, context=context, savepoint=False
                )
        except ValidationError as error:
            form.add_error(None, error)
            doc = None
        except (OSError, DatabaseError) as error:
            log_original_failure("Register work document", error, work_id=work_pk)
            form.add_error(
                None, "Регистрация не подтверждена. Проверьте архив перед повтором."
            )
            doc = None
        finally:
            if prepared is not None and not publishing:
                originals.discard_unpublished_original(prepared)
        if doc is not None:
            # Архив уже сохранён: не отменяем регистрацию при неудаче следующей транзакции связи.
            try:
                with transaction.atomic():
                    work = get_object_or_404(
                        Work.objects.select_for_update(), pk=work_pk
                    )
                    link_originals(work, [doc], purpose)
                    record(
                        work,
                        request.user,
                        WorkKind.ATTACHED,
                        documents=[doc],
                        changes={"purpose": {"before": None, "after": purpose}},
                    )
            except (DatabaseError, Http404) as error:
                log_original_failure(
                    "Attach registered original",
                    error,
                    work_id=work_pk,
                    document_id=doc.pk,
                )
                messages.warning(
                    request,
                    "Документ сохранён, но его связь с работой не подтверждена. Проверьте работу перед повтором.",
                )
                response = redirect(
                    detail_back(
                        request,
                        "documents:document_detail",
                        "documents:document_list",
                        doc.pk,
                    )
                )
                if action_shell(request):
                    return HttpResponse(headers={"HX-Redirect": response.url})
                return response
            return work_saved(request, work)
    back = work_back(work, request)
    return form_page(
        request,
        "Зарегистрировать документ",
        form,
        back=back,
        work=work,
        purpose=purpose,
        attach_mode="upload",
    )


@login_required
@require_http_methods(["GET", "POST"])
@atomic_post
def attachment_create(request, pk, purpose):
    """Задаёт назначение оригинала; для закрытой работы пишет только факт."""
    require(can_read_document(request.user))
    work = work_for_change(request, pk)
    if purpose not in {Purpose.BASIS, Purpose.MATERIAL}:
        raise Http404
    form = AttachmentForm(request.POST if request.method == "POST" else None)
    if form_submitted(request, form):
        doc = form.cleaned_data["document"]
        # Для закрытой работы сохраняем лишь факт; существующий оригинал не меняется.
        if work.is_open:
            _, created = WorkDocument.objects.get_or_create(
                work=work, document=doc, purpose=purpose
            )
        else:
            created = True
        if created:
            record(
                work,
                request.user,
                WorkKind.ATTACHED,
                documents=[doc],
                changes={"purpose": {"before": None, "after": purpose}},
            )
        return work_saved(request, work)
    return form_page(
        request,
        "Выбрать документ",
        form,
        work=work,
        back=work_back(work, request),
        purpose=purpose,
        attach_mode="existing",
    )


@login_required
@require_http_methods(["GET", "POST"])
@atomic_post
def attachment_correct(request, pk, link_pk):
    """Удаляет ошибочную текущую связь и сохраняет доказательство исправления в истории."""
    require(can_read_document(request.user))
    work = work_for_change(request, pk)
    require(can_manage(request.user, work))
    link = get_object_or_404(work.attachments.select_related("document"), pk=link_pk)
    form = CorrectEntryForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        record(
            work,
            request.user,
            WorkKind.CORRECTION,
            text=form.cleaned_data["text"],
            documents=[link.document],
            changes={"purpose": {"before": link.purpose, "after": None}},
        )
        link.delete()  # Удаляется только текущая связь; история и оригинал сохраняются.
        return work_saved(request, work)
    return form_page(
        request,
        "Исправить ошибочную текущую связь",
        form,
        work=work,
        back=work_back(work, request),
    )
