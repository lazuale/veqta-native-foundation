"""HTTP-ответы, формы и представление истории работы."""

from datetime import datetime

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone

from catalogs.forms import clean_name_fields
from catalogs.models import (
    Department,
    Direction,
    DocumentKind,
    Employee,
    Equipment,
    OperationKind,
    Organization,
)
from documents.forms import DocumentForm, document_name_preview
from documents.models import Document
from documents.queries import document_choice_labels, document_match
from shared.access import require
from shared.http import (
    action_shell,
    conflict_response,
    detail_back,
    form_response,
    hx_target,
    preview_response,
    safe_list_return,
    variant,
)

from .access import can_read_work
from .forms import validate_action_form
from .models import Priority, Purpose, Work
from .naming import work_name


def work_for_change(request, pk, *, lock=True):
    """Проверяет штатное право изменения и при необходимости блокирует строку Work."""
    require(request.user.has_perm("activity.change_work"))
    qs = (
        Work.objects.select_for_update()
        if lock and request.method == "POST"
        else Work.objects.all()
    )
    return get_object_or_404(qs, pk=pk)


def form_submitted(request, form):
    """Отличает сохранение от навигации по архиву."""
    if request.method != "POST" or "_document_picker" in request.POST:
        return False
    return validate_action_form(form)


def prepare_document_choices(form, data, *, picker_field=None):
    """Ограниченный список для отображения; Django проверяет выбранные ID по полному разрешённому queryset."""
    target, _, requested_page = data.get("_document_picker", "").partition(":")
    for name, field in form.fields.items():
        if picker_field and name != picker_field:
            continue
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
        matches = qs.filter(document_match(query)) if query else qs
        page = Paginator(document_choice_labels(matches), 25).get_page(page_number)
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
            documents.update(
                {
                    doc.pk: doc
                    for doc in document_choice_labels(qs.filter(pk__in=missing))
                }
            )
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


def name_preview(request, form):
    """Только чтение: проверяем существующие разрешённые значения справочников."""
    if isinstance(form, DocumentForm):
        return document_name_preview(request.GET, form)
    if "operation_kind" not in form.fields:
        return ""
    try:
        cleaned = clean_name_fields(request.GET, form, ("operation_kind",))
        return work_name(
            cleaned["operation_kind"],
            cleaned["direction"],
            cleaned["organizations"],
            cleaned["departments"],
            cleaned["period_start"],
            cleaned["period_end"],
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
        if not isinstance(form, DocumentForm) and (
            "direction" not in form.fields
            or not {
                "operation_kind",
                "document_kind",
            }.intersection(form.fields)
        ):
            raise Http404
        return preview_response(request, name_preview(request, form))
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
    return form_response(
        request,
        title,
        form,
        back=back,
        work=work,
        document=document,
        submit_label=submit_label,
        danger=danger,
        related_request=related_request,
        entry=entry,
        fields_template="activity/fields.html",
        action_context_template="activity/action_context.html",
        purpose=purpose,
        purposes=(("basis", "Основание"), ("material", "Материал")),
        attach_mode=attach_mode,
        list_return=safe_list_return(request, "activity:work_list"),
        picker_navigation=request.method == "POST"
        and "_document_picker" in request.POST,
    )


def work_back(work, request):
    """Ссылка на карточку с адресом исходного разрешённого реестра."""
    return detail_back(request, "activity:work_detail", "activity:work_list", work.pk)


def work_saved(request, work):
    """Формирует маркер успеха панели либо редирект после успешного действия."""
    if action_shell(request):
        if can_read_work(request.user):
            return variant(
                render(
                    request, "components/action_saved.html", {"message": "Сохранено."}
                )
            )
        messages.success(request, "Сохранено.")
        return variant(HttpResponse(headers={"HX-Redirect": reverse("home")}))
    messages.success(request, "Сохранено.")
    return (
        redirect(work_back(work, request))
        if can_read_work(request.user)
        else redirect("home")
    )


def conflict(request, work, text="Работа изменилась. Откройте актуальную карточку."):
    """HTTP 409 сообщает о смене состояния; не выполняет действие повторно."""
    return conflict_response(request, back=work_back(work, request), text=text)


def change_lines(entries, *, show_docs=True, user=None):
    """Разрешает ID в актуальные названия и скрывает сведения о документах без права чтения."""
    references = {
        "direction": (Direction, "name", "Направление"),
        "operation_kind": (OperationKind, "name", "Вид операции"),
        "document_kind": (DocumentKind, "name", "Вид документа"),
        "organizations": (Organization, "name", "Организации"),
        "departments": (Department, "name", "Подразделения"),
        "assignee": (get_user_model(), "username", "Ответственный"),
        "assignee_at": (get_user_model(), "username", "Ответственный при завершении"),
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
        "context_origin": "Контекст регистрации",
        "document_date": "Дата документа",
        "purpose": "Назначение",
    }
    # Один запрос на модель для всей страницы, включая отсутствующие ID.
    entries = list(entries)
    wanted = {}
    for entry in entries:
        for field, pair in entry.changes.items():
            if field not in references:
                continue
            model, attr, _ = references[field]
            ids = wanted.setdefault((model, attr), set())
            for value in (pair["before"], pair["after"]):
                if value is not None and value != "" and value != []:
                    ids.update(value if isinstance(value, list) else [value])
    cache = {
        model: dict(model.objects.filter(pk__in=ids).values_list("pk", attr))
        for (model, attr), ids in wanted.items()
        if ids
    }

    def display(field, value):
        if value is None or value == "" or value == []:
            return "—"
        if field in references:
            model, _, _ = references[field]
            ids = value if isinstance(value, list) else [value]
            return ", ".join(
                cache.get(model, {}).get(pk, "Недоступное значение") for pk in ids
            )
        if field == "context_origin":
            return {"standalone": "Самостоятельный", "inherited": "Из работы"}.get(
                value, str(value)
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

    from catalogs.card_criteria import SUBJECT_CHOICES, Action, Discrepancy, System

    subject_names = dict(SUBJECT_CHOICES)
    permitted = {
        key: model
        for key, model in (("employees", Employee), ("equipment", Equipment))
        if user is not None and user.has_perm("catalogs.view_" + model._meta.model_name)
    }
    names = {}
    for key, model in (
        *permitted.items(),
        ("organization_at_id", Organization),
        ("department_at_id", Department),
    ):
        ids = {
            value
            for entry in entries
            for snap in entry.changes.get("card_context_v2", {}).values()
            if snap
            for collection in permitted
            for row in snap.get(collection, [])
            if (value := row.get("object_id" if key == collection else key))
            and (key == collection or key.endswith("_id"))
        }
        names[key] = (
            {obj.pk: str(obj) for obj in model.objects.filter(pk__in=ids)}
            if ids
            else {}
        )

    def context_display(snap):
        if not snap:
            return "—"
        parts = []
        for key, choices in (("action", Action.choices), ("systems", System.choices)):
            if snap.get(key):
                parts.append(dict(choices).get(snap[key], snap[key]))
        parts.extend(
            dict(Discrepancy.choices).get(code, code)
            for code in snap.get("discrepancies", [])
        )
        if snap.get("personnel_effective_on"):
            parts.append("Дата кадрового действия: " + snap["personnel_effective_on"])

        def subject_text(item):
            origin = " (контекст)" if item.get("origin") == "context" else ""
            dates = (
                f" [{item['period_start']}–{item['period_end']}]"
                if item.get("period_start")
                else ""
            )
            return subject_names.get(item["code"], item["code"]) + origin + dates

        parts.extend(subject_text(item) for item in snap.get("subjects", []))
        for collection in permitted:
            for row in snap.get(collection, []):
                text = names[collection].get(row["object_id"], "Недоступное значение")
                if row.get("origin") == "context":
                    text += " (контекст)"
                for key in ("organization_at_id", "department_at_id"):
                    if row.get(key):
                        text += " · " + names[key].get(row[key], "Недоступное значение")
                if row.get("affiliation_on"):
                    text += " · " + row["affiliation_on"]
                if row.get("period_start"):
                    text += f" [{row['period_start']}–{row['period_end']}]"
                text += "".join(
                    " · " + subject_text(item) for item in row.get("subjects", [])
                )
                parts.append(text)
        return "; ".join(parts) or "—"

    for entry in entries:
        entry.change_lines = []
        for field, pair in entry.changes.items():
            if field == "card_context_v2":
                before, after = (
                    context_display(pair[key]) for key in ("before", "after")
                )
                if before != after:
                    entry.change_lines.append(
                        f"Предметный контекст: {before} → {after}"
                    )
                continue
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
