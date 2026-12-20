"""Общие вспомогательные функции представлений, форм и истории."""

from datetime import UTC, datetime
from urllib.parse import urlencode

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_vary_headers

from .access import can_correct_document, can_read_document, can_read_work, require
from .models import (
    Direction,
    Document,
    DocumentKind,
    OperationKind,
    Organization,
    Priority,
    Purpose,
    Site,
    Work,
    WorkDocument,
    WorkEntry,
    WorkKind,
    WorkStatus,
)
from .naming import document_name, work_name


def work_queryset():
    """Загружает связи, используемые при отображении названия и ответственного."""
    return Work.objects.select_related(
        "assignee", "creator", "direction", "operation_kind"
    ).prefetch_related("organizations", "sites")


def document_queryset():
    """Загружает реквизиты и связи для списка и карточки оригинала."""
    return Document.objects.select_related(
        "registrar", "direction", "document_kind"
    ).prefetch_related("organizations", "sites")


def work_for_change(request, pk, *, lock=True):
    """Проверяет штатное право изменения и при необходимости блокирует строку Work."""
    require(request.user.has_perm("activity.change_work"))
    qs = (
        Work.objects.select_for_update()
        if lock and request.method == "POST"
        else Work.objects.all()
    )
    return get_object_or_404(qs, pk=pk)


def doc_for_change(request, pk):
    """Проверяет право изменения и принадлежность регистрации либо право коррекции архива."""
    require(request.user.has_perm("activity.change_document"))
    qs = (
        Document.objects.select_for_update()
        if request.method == "POST"
        else Document.objects.all()
    )
    doc = get_object_or_404(qs, pk=pk)
    require(can_correct_document(request.user, doc))
    return doc


def active(work):
    return work.status == WorkStatus.OPEN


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


def form_submitted(request, form):
    """Отличает сохранение от навигации по архиву; проверяет основную и вложенные формы."""
    if request.method != "POST" or "_document_picker" in request.POST:
        return False
    valid = form.is_valid()
    for child in getattr(form, "inline_uploads", {}).values():
        if child.is_bound:
            valid = child.is_valid() and valid
    basis = getattr(form, "inline_uploads", {}).get("basis")
    if valid and basis and basis.is_bound and form.cleaned_data.get("basis"):
        form.add_error(
            "basis",
            "Выберите основание из архива или загрузите новое, не оба варианта.",
        )
        return False
    return valid


def prepare_document_choices(form, data, *, picker_field=None):
    """Ограниченный список для отображения; Django проверяет выбранные ID по полному разрешённому queryset."""
    target, _, requested_page = data.get("_document_picker", "").partition(":")
    for name, field in form.fields.items():
        if not isinstance(
            field, (forms.ModelChoiceField, forms.ModelMultipleChoiceField)
        ):
            continue
        if field.queryset.model is not Document:
            continue
        query = data.get(name + "_q", "")[:200].strip()
        page_number = (
            requested_page if target == name else data.get(name + "_page", "1")
        )
        qs = field.queryset
        matches = qs.filter(document_match(query)).distinct() if query else qs
        page = Paginator(matches, 25).get_page(page_number)
        selected = data.getlist(name) if picker_field == name else form[name].value()
        if not isinstance(selected, (list, tuple)):
            selected = [selected]
        ids = set()
        for value in selected:
            value = str(value)
            if (
                value.isascii()
                and value.isdecimal()
                and len(value) <= 19
                and 0 < int(value) <= 2**63 - 1
            ):
                ids.add(int(value))
        # Страница ограничивает HTML, но выбранные ранее разрешённые ID должны остаться в форме.
        documents = {doc.pk: doc for doc in page.object_list}
        missing = ids - documents.keys()
        if missing:
            documents.update({doc.pk: doc for doc in qs.filter(pk__in=missing)})
        choices = [
            (doc.pk, field.label_from_instance(doc)) for doc in documents.values()
        ]
        if getattr(field, "empty_label", None) is not None:
            choices.insert(0, ("", field.empty_label))
        field.widget.choices = choices
        if picker_field == name:
            valid = [pk for pk in documents if pk in ids]
            form.initial[name] = (
                valid
                if isinstance(field, forms.ModelMultipleChoiceField)
                else (valid[0] if valid else None)
            )
        field.inline_original = getattr(form, "inline_uploads", {}).get(name)
        field.document_picker = {
            "query": query,
            "page": page,
            "selected": len(ids & documents.keys()),
        }


def hx_target(request):
    """История браузера требует полной страницы, даже при наличии HX-Request."""
    if (
        request.headers.get("HX-Request") != "true"
        or request.headers.get("HX-History-Restore-Request") == "true"
    ):
        return ""
    # HTMX 4 передаёт селектор, например div#action-panel-content.
    return request.headers.get("HX-Target", "").rsplit("#", 1)[-1]


def action_shell(request):
    """Разрешены только два контейнера действий; произвольный ID не создаёт панель."""
    target = hx_target(request)
    return (
        target.removesuffix("-content")
        if target in {"action-panel-content", "action-modal-content"}
        else ""
    )


def variant(response):
    """Разделяет варианты ответа в HTTP-кешах по заголовкам HTMX."""
    patch_vary_headers(
        response, ("HX-Request", "HX-Target", "HX-History-Restore-Request")
    )
    return response


def name_preview(request, form):
    """Только чтение: проверяем существующие разрешённые значения справочников."""
    data = request.GET
    names = ("direction", "organizations", "sites", "period_start", "period_end")
    is_work = "operation_kind" in form.fields
    names += (
        ("operation_kind",) if is_work else ("document_kind", "number", "document_date")
    )
    try:
        cleaned = {}
        for name in names:
            field = form.fields[name]
            value = (
                data.getlist(name)
                if isinstance(field, forms.ModelMultipleChoiceField)
                else data.get(name)
            )
            cleaned[name] = field.clean(value)
        start, end = cleaned["period_start"], cleaned["period_end"]
        if bool(start) != bool(end) or (start and start > end):
            raise ValidationError("Неполный период")
        context = (cleaned["organizations"], cleaned["sites"], start, end)
        if is_work:
            return work_name(cleaned["operation_kind"], cleaned["direction"], *context)
        original = (
            getattr(form.instance, "original_name", "")
            or data.get("preview_original", "")[:255]
        )
        return document_name(
            cleaned["document_kind"],
            cleaned["number"],
            cleaned["document_date"],
            *context,
            original,
        )
    except ValidationError:
        return ""


def form_page(
    request,
    title,
    form,
    *,
    back,
    work=None,
    document=None,
    related_request=None,
    entry=None,
    purpose=None,
    attach_mode=None,
    submit_label=None,
    danger=False,
):
    """Возвращает обычную страницу, панель действия или разрешённый фрагмент чтения."""
    if (
        request.method == "GET"
        and request.GET.get("_preview") == "1"
        and hx_target(request) == "name-preview"
    ):
        if "direction" not in form.fields or not {
            "operation_kind",
            "document_kind",
        }.intersection(form.fields):
            raise Http404
        response = render(
            request,
            "activity/name_preview.html",
            {"preview": name_preview(request, form)},
        )
        response["Cache-Control"] = "private, no-store"
        return variant(response)
    picker_field = (
        request.GET.get("_picker")
        if request.method == "GET" and hx_target(request)
        else None
    )
    if picker_field and (
        picker_field not in form.fields
        or hx_target(request) != form[picker_field].auto_id + "_choices"
    ):
        raise Http404
    prepare_document_choices(
        form,
        request.POST if request.method == "POST" else request.GET,
        picker_field=picker_field,
    )
    if picker_field:
        field = form[picker_field]
        if not getattr(field.field, "document_picker", None):
            raise Http404
        return variant(
            render(request, "activity/picker_choices.html", {"field": field})
        )
    shell = action_shell(request)
    return variant(
        render(
            request,
            "activity/action_fragment.html" if shell else "activity/form.html",
            {
                "title": title,
                "form": form,
                "back": back,
                "work": work,
                "document": document,
                "submit_label": submit_label,
                "danger": danger,
                "shell": shell,
                "related_request": related_request,
                "entry": entry,
                "purpose": purpose,
                "purposes": (("basis", "Основание"), ("material", "Материал")),
                "attach_mode": attach_mode,
                "list_return": safe_list_return(request, "activity:work_list"),
                "picker_navigation": request.method == "POST"
                and "_document_picker" in request.POST,
            },
        )
    )


def safe_list_return(request, list_name):
    """Принимает только локальный адрес доступного пользователю реестра."""
    allowed = reverse(list_name)
    target = request.GET.get("return", "")
    registries = []
    if can_read_work(request.user):
        registries.append(reverse("activity:work_list"))
    if can_read_document(request.user):
        registries.append(reverse("activity:document_list"))
    return (
        target
        if any(target == path or target.startswith(path + "?") for path in registries)
        else allowed
    )


def work_back(work, request):
    """Ссылка на карточку с адресом исходного разрешённого реестра."""
    path = reverse("activity:work_detail", args=[work.pk])
    return (
        path
        + "?"
        + urlencode({"return": safe_list_return(request, "activity:work_list")})
    )


def doc_back(document, request):
    """Ссылка на оригинал с адресом исходного разрешённого реестра."""
    path = reverse("activity:document_detail", args=[document.pk])
    return (
        path
        + "?"
        + urlencode({"return": safe_list_return(request, "activity:document_list")})
    )


def work_saved(request, work):
    """Формирует маркер успеха панели либо редирект после успешного действия."""
    messages.success(request, "Сохранено.")
    if action_shell(request):
        if can_read_work(request.user):
            return variant(
                HttpResponse('<div data-action-saved role="status">Сохранено.</div>')
            )
        return variant(HttpResponse(headers={"HX-Redirect": reverse("activity:home")}))
    return (
        redirect(work_back(work, request))
        if can_read_work(request.user)
        else redirect("activity:home")
    )


def document_saved(request, document):
    """После записи ведёт в разрешённую карточку либо на домашний маршрут."""
    messages.success(request, "Документ зарегистрирован или уточнён.")
    return (
        redirect(doc_back(document, request))
        if can_read_document(request.user)
        else redirect("activity:home")
    )


def conflict(request, work, text="Работа изменилась. Откройте актуальную карточку."):
    """HTTP 409 сообщает о смене состояния; не выполняет действие повторно."""
    shell = action_shell(request)
    return variant(
        render(
            request,
            "activity/action_conflict.html" if shell else "activity/conflict.html",
            {"text": text, "back": work_back(work, request), "shell": shell},
            status=409,
        )
    )


def record(
    work,
    user,
    kind,
    *,
    text="",
    data=None,
    related_request=None,
    documents=(),
    changes=None,
    corrects=None,
):
    """Добавляет фактическую запись и ссылки на оригиналы; вызывается в транзакции действия."""
    data = data or {}
    item = WorkEntry.objects.create(
        work=work,
        actor=user,
        kind=kind,
        text=text,
        request=related_request,
        occurred_on=data.get("occurred_on"),
        occurred_at=data.get("occurred_at"),
        changes=changes or {},
        corrects=corrects,
    )
    item.documents.set(documents)


def link_originals(work, documents, purpose):
    """Текущие связи добавляются только для открытой работы."""
    if active(work):
        for document in documents:
            WorkDocument.objects.get_or_create(
                work=work, document=document, purpose=purpose
            )


def lifecycle_anchor(work):
    """Последний факт изменения жизненного цикла или назначения; 0 для пустой истории."""
    return (
        work.entries.filter(
            kind__in=[
                WorkKind.CREATED,
                WorkKind.COMPLETED,
                WorkKind.CANCELLED,
                WorkKind.REOPENED,
                WorkKind.ASSIGNED,
            ]
        )
        .order_by("-pk")
        .values_list("pk", flat=True)
        .first()
        or 0
    )


def request_anchor(item):
    """Последний факт отправки или смены состояния запроса; 0 для пустой истории."""
    return (
        item.entries.filter(
            kind__in=[
                WorkKind.REQUESTED,
                WorkKind.FULFILLED,
                WorkKind.REQUEST_CANCELLED,
                WorkKind.REQUEST_REOPENED,
            ]
        )
        .order_by("-pk")
        .values_list("pk", flat=True)
        .first()
        or 0
    )


def current_values(obj, names):
    """Снимок реквизитов для журнала изменений: ID, даты и моменты в UTC."""
    values = {}
    for name in names:
        value = getattr(obj, name)
        if hasattr(value, "all"):
            values[name] = sorted(value.values_list("pk", flat=True))
        elif hasattr(value, "pk"):
            values[name] = value.pk
        elif isinstance(value, datetime):
            values[name] = value.astimezone(UTC).isoformat()
        elif hasattr(value, "isoformat"):
            values[name] = value.isoformat()
        else:
            values[name] = value
    return values


def changed_values(before, after):
    """В историю попадают только изменившиеся поля в формате before/after."""
    return {
        name: {"before": before[name], "after": value}
        for name, value in after.items()
        if before[name] != value
    }


def change_lines(entries, *, show_docs=True):
    """Разрешает ID в актуальные названия и скрывает сведения о документах без права чтения."""
    references = {
        "direction": (Direction, "name", "Направление"),
        "operation_kind": (OperationKind, "name", "Вид операции"),
        "document_kind": (DocumentKind, "name", "Вид документа"),
        "organizations": (Organization, "name", "Организации"),
        "sites": (Site, "name", "Участки"),
        "assignee": (get_user_model(), "username", "Ответственный"),
    }
    labels = {
        "description": "Пояснение",
        "context_note": "Пояснение",
        "priority": "Приоритет",
        "due_date": "Срок",
        "next_check_at": "Следующий контроль",
        "period_start": "Период с",
        "period_end": "Период по",
        "number": "Номер",
        "document_date": "Дата документа",
        "purpose": "Назначение",
    }
    # Кеш локален для одной страницы: показываем актуальные названия по ID из истории.
    cache = {}

    def display(field, value):
        if value is None or value == "" or value == []:
            return "—"
        if field in references:
            model, attr, _ = references[field]
            ids = value if isinstance(value, list) else [value]
            missing = [pk for pk in ids if (model, pk) not in cache]
            if missing:
                for pk, name in model.objects.filter(pk__in=missing).values_list(
                    "pk", attr
                ):
                    cache[model, pk] = name
            return ", ".join(
                cache.get((model, pk), "Недоступное значение") for pk in ids
            )
        if field == "priority":
            return Priority(value).label
        if field == "purpose":
            return Purpose(value).label
        if field == "next_check_at":
            return timezone.localtime(datetime.fromisoformat(value)).strftime(
                "%d.%m.%Y %H:%M"
            )
        return str(value)

    for entry in entries:
        entry.change_lines = []
        for field, pair in entry.changes.items():
            if field == "purpose" and not show_docs:
                continue
            label = (
                references[field][2]
                if field in references
                else labels.get(field, field)
            )
            entry.change_lines.append(
                f"{label}: {display(field, pair['before'])} → {display(field, pair['after'])}"
            )
