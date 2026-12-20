"""Рабочие формы, запросы и фиксация фактической хронологии."""

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST

from shared.access import require
from shared.forms import changed_values, current_values

from .access import can_manage
from .forms import (
    AnswerForm,
    AssignmentForm,
    AttentionForm,
    CompletedWorkForm,
    CorrectEntryForm,
    DocumentOrTextForm,
    NoteForm,
    ReasonForm,
    RequestControlForm,
    RequestForm,
    ResultForm,
    WorkForm,
    configure_inline_uploads,
)
from .models import Purpose, RequestStatus, WorkDocument, WorkKind, WorkStatus
from .originals import prepared_context_originals, register_context_originals
from .view_helpers import (
    active,
    conflict,
    form_page,
    form_submitted,
    lifecycle_anchor,
    link_originals,
    record,
    request_anchor,
    work_back,
    work_for_change,
    work_saved,
)


@login_required
@require_http_methods(["GET", "POST"])
def work_create(request, completed=False):
    """Создаёт открытую работу или фиксирует уже выполненную работу с результатом."""
    require(request.user.has_perm("activity.add_work"))
    cls = CompletedWorkForm if completed else WorkForm
    form = cls(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
        user=request.user,
    )
    configure_inline_uploads(
        form, request.user, ("basis", "result_documents") if completed else ("basis",)
    )
    if form_submitted(request, form):
        with prepared_context_originals(form, request.user) as prepared:
            if prepared is not None:
                with transaction.atomic():
                    resolved = register_context_originals(form, prepared)
                    if resolved is None:
                        return form_page(
                            request,
                            "Уже выполнено" if completed else "Новая работа",
                            form,
                            back=reverse("home"),
                        )
                    work = form.save(commit=False)
                    # Уже выполненная работа создаётся сразу закрытой, без фиктивного перехода.
                    work.creator = request.user
                    if completed:
                        work.assignee = request.user
                        work.status = WorkStatus.COMPLETED
                    work.save()
                    form.save_m2m()
                    basis = resolved["basis"]
                    if basis:
                        WorkDocument.objects.get_or_create(
                            work=work, document=basis, purpose=Purpose.BASIS
                        )
                        record(
                            work,
                            request.user,
                            WorkKind.ATTACHED,
                            documents=[basis],
                            changes={
                                "purpose": {"before": None, "after": Purpose.BASIS}
                            },
                        )
                    if completed:
                        originals = resolved["result_documents"]
                        for doc in originals:
                            WorkDocument.objects.get_or_create(
                                work=work, document=doc, purpose=Purpose.RESULT
                            )
                        record(
                            work,
                            request.user,
                            WorkKind.COMPLETED,
                            text=form.cleaned_data["result"],
                            data=form.cleaned_data,
                            documents=originals,
                        )
                    else:
                        record(work, request.user, WorkKind.CREATED)
                return work_saved(request, work)
    return form_page(
        request,
        "Уже выполнено" if completed else "Новая работа",
        form,
        back=reverse("home"),
    )


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def work_edit(request, pk):
    """Исправляет поля формы, не меняя состояние или назначение через этот путь."""
    work = work_for_change(request, pk)
    require(can_manage(request.user, work))
    form = WorkForm(
        request.POST if request.method == "POST" else None,
        instance=work,
        user=request.user,
    )
    names = [f for f in form.fields if f != "reason"]
    before = current_values(work, names)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        changes = changed_values(before, current_values(saved, names))
        if changes:
            record(
                saved,
                request.user,
                WorkKind.EDITED,
                text=form.cleaned_data.get("reason", ""),
                changes=changes,
            )
        return work_saved(request, saved)
    return form_page(
        request, "Изменить сведения", form, work=work, back=work_back(work, request)
    )


@login_required
@require_POST
@transaction.atomic
def work_claim(request, pk):
    """Занимает только открытую неназначенную работу под блокировкой строки."""
    work = work_for_change(request, pk)
    if (
        not active(work)
        or work.assignee_id is not None
        or str(lifecycle_anchor(work)) != request.POST.get("anchor")
    ):
        return conflict(request, work)
    work.assignee = request.user
    work.save(update_fields=["assignee"])
    record(
        work,
        request.user,
        WorkKind.ASSIGNED,
        changes={"assignee": {"before": None, "after": request.user.pk}},
    )
    return work_saved(request, work)


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def work_assign(request, pk):
    """Передача открытой работы; снять ответственного вправе руководитель."""
    work = work_for_change(request, pk)
    require(can_manage(request.user, work))
    if not active(work):
        return conflict(request, work)
    form = AssignmentForm(
        request.POST if request.method == "POST" else None,
        initial={"anchor": lifecycle_anchor(work), "assignee": work.assignee_id},
    )
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["anchor"] != lifecycle_anchor(work):
            return conflict(request, work)
        target = form.cleaned_data["assignee"]
        if target is None and not request.user.has_perm("activity.manage_work"):
            form.add_error("assignee", "Снять назначение может руководитель.")
        else:
            old = work.assignee_id
            work.assignee = target
            if old != work.assignee_id:
                work.save(update_fields=["assignee"])
                record(
                    work,
                    request.user,
                    WorkKind.ASSIGNED,
                    text=form.cleaned_data["text"],
                    changes={"assignee": {"before": old, "after": work.assignee_id}},
                )
            return work_saved(request, work)
    return form_page(
        request,
        "Передать / назначить работу",
        form,
        work=work,
        back=work_back(work, request),
    )


@login_required
@require_http_methods(["GET", "POST"])
def work_note(request, pk):
    """Записывает действие; файлы готовятся до блокировки, факт сохраняется вместе со связями."""
    work = work_for_change(request, pk, lock=False)
    form = NoteForm(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
        user=request.user,
    )
    configure_inline_uploads(form, request.user, ("documents",))
    if form_submitted(request, form):
        with prepared_context_originals(form, request.user) as prepared:
            if prepared is not None:
                with transaction.atomic():
                    work = work_for_change(request, pk)
                    resolved = register_context_originals(form, prepared, work)
                    if resolved is not None:
                        docs = resolved["documents"]
                        link_originals(work, docs, Purpose.MATERIAL)
                        record(
                            work,
                            request.user,
                            WorkKind.NOTE,
                            text=form.cleaned_data["text"],
                            data=form.cleaned_data,
                            documents=docs,
                        )
                        return work_saved(request, work)
    return form_page(
        request, "Записать действие", form, work=work, back=work_back(work, request)
    )


@login_required
@require_http_methods(["GET", "POST"])
def work_complete(request, pk):
    """Завершает открытую работу только при актуальном anchor и отсутствии ожидающих запросов."""
    work = work_for_change(request, pk, lock=False)
    require(can_manage(request.user, work))
    if not active(work):
        return conflict(request, work)
    form = ResultForm(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
        user=request.user,
        initial={"anchor": lifecycle_anchor(work)},
    )
    configure_inline_uploads(form, request.user, ("documents",))
    if form_submitted(request, form):
        if form.cleaned_data["anchor"] != lifecycle_anchor(work):
            return conflict(request, work)
        if work.requests.filter(status=RequestStatus.PENDING).exists():
            form.add_error(
                None, "Есть запросы, ожидающие ответа. Сначала обработайте их."
            )
        else:
            with prepared_context_originals(form, request.user) as prepared:
                if prepared is not None:
                    with transaction.atomic():
                        work = work_for_change(request, pk)
                        require(can_manage(request.user, work))
                        # Проверка до файлового ввода-вывода могла устареть; повторяем под блокировкой.
                        if not active(work) or form.cleaned_data[
                            "anchor"
                        ] != lifecycle_anchor(work):
                            return conflict(request, work)
                        if work.requests.filter(status=RequestStatus.PENDING).exists():
                            form.add_error(
                                None,
                                "Есть запросы, ожидающие ответа. Сначала обработайте их.",
                            )
                        else:
                            resolved = register_context_originals(form, prepared, work)
                            if resolved is not None:
                                docs = resolved["documents"]
                                link_originals(work, docs, Purpose.RESULT)
                                work.status = WorkStatus.COMPLETED
                                work.next_check_at = None
                                work.save(update_fields=["status", "next_check_at"])
                                record(
                                    work,
                                    request.user,
                                    WorkKind.COMPLETED,
                                    text=form.cleaned_data["text"],
                                    data=form.cleaned_data,
                                    documents=docs,
                                )
                                return work_saved(request, work)
    return form_page(
        request, "Завершить работу", form, work=work, back=work_back(work, request)
    )


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def work_cancel(request, pk):
    """Отменяет работу и ожидающие запросы одной транзакцией с фактами истории."""
    work = work_for_change(request, pk)
    require(can_manage(request.user, work))
    if not active(work):
        return conflict(request, work)
    form = ReasonForm(
        request.POST if request.method == "POST" else None,
        initial={"anchor": lifecycle_anchor(work)},
    )
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["anchor"] != lifecycle_anchor(work):
            return conflict(request, work)
        # Не оставляем ожидающие запросы у отменённой работы.
        for item in work.requests.filter(status=RequestStatus.PENDING):
            item.status = RequestStatus.CANCELLED
            item.next_check_at = None
            item.save(update_fields=["status", "next_check_at"])
            record(
                work,
                request.user,
                WorkKind.REQUEST_CANCELLED,
                text=form.cleaned_data["text"],
                related_request=item,
            )
        work.status = WorkStatus.CANCELLED
        work.next_check_at = None
        work.save(update_fields=["status", "next_check_at"])
        record(work, request.user, WorkKind.CANCELLED, text=form.cleaned_data["text"])
        return work_saved(request, work)
    return form_page(
        request,
        "Отменить работу",
        form,
        work=work,
        back=work_back(work, request),
        submit_label="Отменить работу",
        danger=True,
    )


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def work_reopen(request, pk):
    """Возобновляет саму работу, не открывая отменённые или исполненные запросы."""
    work = work_for_change(request, pk)
    require(can_manage(request.user, work))
    if active(work):
        return conflict(request, work)
    form = ReasonForm(
        request.POST if request.method == "POST" else None,
        initial={"anchor": lifecycle_anchor(work)},
    )
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["anchor"] != lifecycle_anchor(work):
            return conflict(request, work)
        work.status = WorkStatus.OPEN
        work.save(update_fields=["status"])
        record(work, request.user, WorkKind.REOPENED, text=form.cleaned_data["text"])
        return work_saved(request, work)
    return form_page(
        request,
        "Возобновить работу",
        form,
        work=work,
        back=work_back(work, request),
        submit_label="Возобновить работу",
    )


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def work_attention(request, pk):
    """Изменяет следующий контроль открытой работы с фактом только при разнице."""
    work = work_for_change(request, pk)
    require(can_manage(request.user, work))
    if not active(work):
        return conflict(request, work)
    form = AttentionForm(
        request.POST if request.method == "POST" else None,
        current=work.next_check_at,
        initial={"next_check_at": work.next_check_at},
    )
    if request.method == "POST" and form.is_valid():
        before = current_values(work, ["next_check_at"])
        work.next_check_at = form.cleaned_data["next_check_at"]
        work.save(update_fields=["next_check_at"])
        changes = changed_values(before, current_values(work, ["next_check_at"]))
        if changes:
            record(
                work,
                request.user,
                WorkKind.CONTROL,
                text=form.cleaned_data["text"],
                changes=changes,
            )
        return work_saved(request, work)
    return form_page(
        request, "Следующий контроль", form, work=work, back=work_back(work, request)
    )


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def request_create(request, pk):
    """Создаёт запрос и событие отправки под общей блокировкой его работы."""
    work = work_for_change(request, pk)
    if not active(work):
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
    late = item.status != RequestStatus.PENDING or not active(work)
    form = AnswerForm(
        request.POST if request.method == "POST" else None,
        request.FILES if request.method == "POST" else None,
        user=request.user,
        late=late,
        initial={"anchor": request_anchor(item)},
    )
    configure_inline_uploads(form, request.user, ("documents",))
    if form_submitted(request, form):
        if form.cleaned_data["anchor"] != request_anchor(item):
            return conflict(request, work)
        with prepared_context_originals(form, request.user) as prepared:
            if prepared is not None:
                with transaction.atomic():
                    work, item = get_work_request(request, pk, request_pk)
                    # Ответ, начатый как обычный, не становится поздним молча в ходе сохранения.
                    if form.cleaned_data["anchor"] != request_anchor(item) or late != (
                        item.status != RequestStatus.PENDING or not active(work)
                    ):
                        return conflict(request, work)
                    resolved = register_context_originals(form, prepared, work)
                    if resolved is not None:
                        docs = resolved["documents"]
                        if late:
                            kind = WorkKind.LATE
                        elif form.cleaned_data["assessment"] == "fulfilled":
                            kind = WorkKind.FULFILLED
                            item.status = RequestStatus.FULFILLED
                            item.next_check_at = None
                            item.save(update_fields=["status", "next_check_at"])
                        else:
                            kind = WorkKind.PARTIAL
                        if not late:
                            link_originals(work, docs, Purpose.MATERIAL)
                        record(
                            work,
                            request.user,
                            kind,
                            text=form.cleaned_data["text"],
                            data=form.cleaned_data,
                            related_request=item,
                            documents=docs,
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
    if form_submitted(request, form):
        with prepared_context_originals(form, request.user) as prepared:
            if prepared is not None:
                with transaction.atomic():
                    work, item = get_work_request(request, pk, request_pk)
                    resolved = register_context_originals(form, prepared, work)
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
@transaction.atomic
def request_control(request, pk, request_pk):
    """Меняет плановый срок и контроль ожидающего запроса открытой работы."""
    work, item = get_work_request(request, pk, request_pk)
    require(can_manage(request.user, work))
    if not active(work) or item.status != RequestStatus.PENDING:
        return conflict(request, work)
    form = RequestControlForm(
        request.POST if request.method == "POST" else None,
        current=item.next_check_at,
        due_date=item.due_date,
        initial={"next_check_at": item.next_check_at, "due_date": item.due_date},
    )
    if request.method == "POST" and form.is_valid():
        names = ["due_date", "next_check_at"]
        before = current_values(item, names)
        for name in names:
            setattr(item, name, form.cleaned_data[name])
        item.save(update_fields=names)
        changes = changed_values(before, current_values(item, names))
        if changes:
            record(
                work,
                request.user,
                WorkKind.CONTROL,
                text=form.cleaned_data["text"],
                related_request=item,
                changes=changes,
            )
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
@transaction.atomic
def request_cancel(request, pk, request_pk):
    """Отменяет ожидающий запрос только в открытой работе."""
    work, item = get_work_request(request, pk, request_pk)
    require(can_manage(request.user, work))
    if not active(work) or item.status != RequestStatus.PENDING:
        return conflict(request, work)
    form = ReasonForm(
        request.POST if request.method == "POST" else None,
        initial={"anchor": request_anchor(item)},
    )
    if request.method == "POST" and form.is_valid():
        if form.cleaned_data["anchor"] != request_anchor(item):
            return conflict(request, work)
        item.status = RequestStatus.CANCELLED
        item.next_check_at = None
        item.save(update_fields=["status", "next_check_at"])
        record(
            work,
            request.user,
            WorkKind.REQUEST_CANCELLED,
            text=form.cleaned_data["text"],
            related_request=item,
        )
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
@transaction.atomic
def request_correct(request, pk, request_pk):
    """Исправляет достаточность ответа путём нового факта, не удаляя прежний."""
    work, item = get_work_request(request, pk, request_pk)
    require(can_manage(request.user, work))
    if not active(work) or item.status != RequestStatus.FULFILLED:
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


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def history_correct(request, pk, entry_pk):
    """Уточняет прежний факт без изменения текущего состояния работы."""
    work = work_for_change(request, pk)
    require(can_manage(request.user, work))
    item = get_object_or_404(work.entries, pk=entry_pk)
    form = CorrectEntryForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        record(
            work,
            request.user,
            WorkKind.CORRECTION,
            text=form.cleaned_data["text"],
            corrects=item,
            related_request=item.request,
        )
        return work_saved(request, work)
    return form_page(
        request,
        "Уточнить исторический факт (без изменения состояния)",
        form,
        work=work,
        back=work_back(work, request),
        entry=item,
    )
