"""HTTP-действия над отправленными запросами."""

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_http_methods

from shared.access import require
from shared.forms import bind_edit_token, initial_values
from shared.http import atomic_post

from .access import can_manage
from .forms import (
    AnswerForm,
    DocumentOrTextForm,
    ReasonForm,
    RequestControlForm,
    RequestForm,
    configure_inline_uploads,
)
from .history import record, request_anchor
from .models import Purpose, RequestStatus, WorkKind
from .originals import (
    bind_context_token,
    checked_document_context,
    link_originals,
    prepared_context_originals,
    register_context_originals,
)
from .services import answer_request, cancel_request, set_request_control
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
@atomic_post
def request_create(request, pk):
    """Создаёт запрос и событие отправки под общей блокировкой его работы."""
    work = work_for_change(request, pk)
    if not work.is_open:
        return conflict(request, work)
    form = RequestForm(request.POST if request.method == "POST" else None)
    if not can_manage(request.user, work):
        # Факт отправки фиксирует участник, плановый контроль назначает ответственный или руководитель.
        form.fields.pop("next_check_at")
    if request.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        item.work = work
        item.created_by = request.user
        item.save()
        record(
            work,
            request.user,
            WorkKind.REQUESTED,
            text=f"{item.recipient}: {item.subject}",
            related_request=item,
            data={"occurred_on": item.sent_on, "occurred_at": item.sent_at},
        )
        return work_saved(request, work)
    return form_page(
        request,
        "Новый отправленный запрос",
        form,
        work=work,
        back=work_back(work, request),
    )


def get_work_request(request, pk, request_pk, *, lock=True):
    """Ищет запрос только среди запросов указанной работы."""
    work = work_for_change(request, pk, lock=lock)
    # Строка Work — общая точка сериализации изменений состояния запросов.
    item = get_object_or_404(work.requests, pk=request_pk)
    return work, item


@login_required
@require_http_methods(["GET", "POST"])
def request_answer(request, pk, request_pk):
    """Фиксирует частичный, достаточный либо поздний ответ с повторной проверкой состояния."""
    work, item = get_work_request(request, pk, request_pk, lock=False)
    late = item.status != RequestStatus.PENDING or not work.is_open
    form = AnswerForm(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
        user=request.user,
        late=late,
        initial={"anchor": request_anchor(item)},
    )
    configure_inline_uploads(form, request.user, ("documents",))
    if form.inline_uploads:
        bind_context_token(form, work, request.user)
    if form_submitted(request, form):
        if form.cleaned_data["anchor"] != request_anchor(item):
            return conflict(request, work)
        with prepared_context_originals(form, request.user) as prepared:
            if prepared is not None:
                with transaction.atomic():
                    work, item = get_work_request(request, pk, request_pk)
                    # Ответ, начатый как обычный, не становится поздним молча в ходе сохранения.
                    if form.cleaned_data["anchor"] != request_anchor(item) or late != (
                        item.status != RequestStatus.PENDING or not work.is_open
                    ):
                        return conflict(request, work)
                    context = checked_document_context(form, work) if prepared else None
                    if prepared and context is None:
                        return conflict(
                            request,
                            work,
                            "Контекст работы изменился. Откройте актуальную карточку.",
                        )
                    resolved = register_context_originals(
                        form, prepared, work, checked_context=context
                    )
                    if resolved is not None:
                        answer_request(
                            work,
                            item,
                            request.user,
                            form.cleaned_data,
                            resolved["documents"],
                            late=late,
                        )
                        return work_saved(request, work)
    return form_page(
        request,
        "Поздний ответ" if late else "Зафиксировать ответ",
        form,
        work=work,
        back=work_back(work, request),
        related_request=item,
    )


@login_required
@require_http_methods(["GET", "POST"])
def request_contact(request, pk, request_pk):
    """Фиксирует обращение; при закрытом запросе оригиналы остаются в истории."""
    work, item = get_work_request(request, pk, request_pk, lock=False)
    form = DocumentOrTextForm(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
        user=request.user,
    )
    configure_inline_uploads(form, request.user, ("documents",))
    if form.inline_uploads:
        bind_context_token(form, work, request.user)
    if form_submitted(request, form):
        with prepared_context_originals(form, request.user) as prepared:
            if prepared is not None:
                with transaction.atomic():
                    work, item = get_work_request(request, pk, request_pk)
                    context = checked_document_context(form, work) if prepared else None
                    if prepared and context is None:
                        return conflict(
                            request,
                            work,
                            "Контекст работы изменился. Откройте актуальную карточку.",
                        )
                    resolved = register_context_originals(
                        form, prepared, work, checked_context=context
                    )
                    if resolved is not None:
                        docs = resolved["documents"]
                        if item.status == RequestStatus.PENDING:
                            link_originals(work, docs, Purpose.MATERIAL)
                        record(
                            work,
                            request.user,
                            WorkKind.CONTACT,
                            text=form.cleaned_data["text"],
                            data=form.cleaned_data,
                            documents=docs,
                            related_request=item,
                        )
                        return work_saved(request, work)
    return form_page(
        request,
        "Зафиксировать обращение",
        form,
        work=work,
        back=work_back(work, request),
        related_request=item,
    )


@login_required
@require_http_methods(["GET", "POST"])
@atomic_post
def request_control(request, pk, request_pk):
    """Меняет плановый срок и контроль ожидающего запроса открытой работы."""
    work, item = get_work_request(request, pk, request_pk)
    require(can_manage(request.user, work))
    if not work.is_open or item.status != RequestStatus.PENDING:
        return conflict(request, work)
    form = RequestControlForm(
        request.POST if request.method == "POST" else None,
        current=item.next_check_at,
        due_date=item.due_date,
        initial={"next_check_at": item.next_check_at, "due_date": item.due_date},
    )
    before = initial_values(form, ("due_date", "next_check_at"))
    if not bind_edit_token(form, item, before):
        return conflict(
            request,
            work,
            "Срок или контроль запроса изменились. Откройте актуальную карточку.",
        )
    if request.method == "POST" and form.is_valid():
        set_request_control(work, item, request.user, form.cleaned_data)
        return work_saved(request, work)
    return form_page(
        request,
        "Срок и контроль запроса",
        form,
        work=work,
        back=work_back(work, request),
        related_request=item,
    )


@login_required
@require_http_methods(["GET", "POST"])
@atomic_post
def request_cancel(request, pk, request_pk):
    """Отменяет ожидающий запрос только в открытой работе."""
    work, item = get_work_request(request, pk, request_pk)
    require(can_manage(request.user, work))
    if not work.is_open or item.status != RequestStatus.PENDING:
        return conflict(request, work)
    form = ReasonForm(
        request.POST if request.method == "POST" else None,
        initial={"anchor": request_anchor(item)},
    )
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["anchor"] != request_anchor(item):
            return conflict(request, work)
        cancel_request(work, item, request.user, text=form.cleaned_data["text"])
        return work_saved(request, work)
    return form_page(
        request,
        "Отменить запрос",
        form,
        work=work,
        back=work_back(work, request),
        related_request=item,
        submit_label="Отменить запрос",
        danger=True,
    )


@login_required
@require_http_methods(["GET", "POST"])
@atomic_post
def request_correct(request, pk, request_pk):
    """Исправляет достаточность ответа путём нового факта, не удаляя прежний."""
    work, item = get_work_request(request, pk, request_pk)
    require(can_manage(request.user, work))
    if not work.is_open or item.status != RequestStatus.FULFILLED:
        return conflict(
            request,
            work,
            "Для исправления достаточности нужна открытая работа и исполненный запрос.",
        )
    fact = item.entries.filter(kind=WorkKind.FULFILLED).first()
    if not fact or fact.pk != request_anchor(item):
        return conflict(request, work)
    form = ReasonForm(
        request.POST if request.method == "POST" else None, initial={"anchor": fact.pk}
    )
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["anchor"] != fact.pk:
            return conflict(request, work)
        item.status = RequestStatus.PENDING
        item.save(update_fields=["status"])
        record(
            work,
            request.user,
            WorkKind.REQUEST_REOPENED,
            text=form.cleaned_data["text"],
            related_request=item,
            corrects=fact,
        )
        return work_saved(request, work)
    return form_page(
        request,
        "Исправить достаточность ответа",
        form,
        work=work,
        back=work_back(work, request),
        related_request=item,
    )
