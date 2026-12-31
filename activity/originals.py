"""Привязка оригиналов к действию в рабочем процессе."""

import json
from contextlib import contextmanager
from copy import deepcopy

from django import forms
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import DatabaseError, transaction
from django.utils.crypto import constant_time_compare, salted_hmac

from catalogs.card_criteria import SUBJECT_CHOICES
from catalogs.card_labels import address_label
from catalogs.card_snapshot import snapshot
from catalogs.models import Employee, Equipment
from documents.originals import (
    discard_unpublished_original,
    log_original_failure,
    prepare_original,
    register_original,
)
from shared.changes import canonical_value

from .models import WorkDocument


def document_context(work):
    return inherited_criteria(snapshot(work))


def context_token(work, *, payload=None):
    """HMAC охватывает только наследуемый контекст; токен не содержит идентификаторов."""
    values = {
        key: canonical_value(getattr(work, key))
        for key in (
            "direction_id",
            "operation_kind_id",
            "organizations",
            "departments",
            "period_start",
            "period_end",
        )
    }
    values["criteria"] = document_context(work) if payload is None else payload
    encoded = json.dumps(
        {"work": work.pk, "context": values}, sort_keys=True, separators=(",", ":")
    )
    return salted_hmac(
        "veqta.inline-context.v1", encoded, algorithm="sha256"
    ).hexdigest()


def bind_context_token(form, work, user, *, payload=None):
    payload = document_context(work) if payload is None else payload
    form.fields["context_token"] = forms.CharField(
        widget=forms.HiddenInput, required=False
    )
    form.initial["context_token"] = context_token(work, payload=payload)
    fields = [
        child.fields["address_subset"]
        for child in (form, *getattr(form, "inline_uploads", {}).values())
        if "address_subset" in child.fields
    ]
    if fields:
        attrs = subset_attributes(user, payload)
        for field in fields:
            field.widget.attrs.update(attrs)


def subset_attributes(user, payload):
    """Формирует единый доступный по правам контекст для всех вложений действия."""
    choices = {}
    for collection, model in (("employees", Employee), ("equipment", Equipment)):
        if not user.has_perm("catalogs.view_" + model._meta.model_name):
            continue
        labels = {
            x.pk: address_label(x)
            for x in model.objects.filter(
                pk__in=[row["object_id"] for row in payload[collection]]
            ).select_related("organization")
        }
        choices[collection] = [
            {**row, "label": labels.get(row["object_id"], "Недоступное значение")}
            for row in payload[collection]
        ]
    return {
        "data-inline-context": json.dumps(choices, ensure_ascii=False),
        "data-inline-subjects": json.dumps(dict(SUBJECT_CHOICES), ensure_ascii=False),
    }


def subset_context(payload, subset, user):
    """Выбирает только адреса и связи, уже входящие в подписанный контекст."""
    require_context_access(user, payload)
    if subset is None:
        return payload
    if not isinstance(subset, dict) or set(subset) != {"employees", "equipment"}:
        raise ValidationError("Некорректный адресный контекст документа.")
    result = deepcopy(payload)
    confirmed = set()
    for collection in ("employees", "equipment"):
        selected = subset[collection]
        if not isinstance(selected, list):
            raise ValidationError("Некорректный список объектов документа.")
        source = {row["object_id"]: row for row in payload[collection]}
        result[collection] = []
        seen = set()
        for item in selected:
            if (
                not isinstance(item, dict)
                or set(item) != {"object_id", "subjects"}
                or type(item["object_id"]) is not int
                or item["object_id"] not in source
                or item["object_id"] in seen
                or not isinstance(item["subjects"], list)
                or any(not isinstance(code, str) for code in item["subjects"])
            ):
                raise ValidationError("Объект не относится к контексту работы.")
            seen.add(item["object_id"])
            row = deepcopy(source[item["object_id"]])
            codes = set(item["subjects"])
            if codes - {mapping["code"] for mapping in row["subjects"]}:
                raise ValidationError("Предмет не относится к выбранному объекту.")
            row["origin"] = "confirmed"
            row["subjects"] = [
                {**mapping, "origin": "confirmed"}
                for mapping in row["subjects"]
                if mapping["code"] in codes
            ]
            confirmed.update(codes)
            result[collection].append(row)
    for item in result["subjects"]:
        if item["code"] in confirmed:
            item["origin"] = "confirmed"
    return result


def checked_document_context(form, work):
    """Однократно читает данные под блокировкой работы и возвращает проверенный контекст."""
    payload = document_context(work)
    provided = form.data.get("context_token", "")
    if provided:
        valid = constant_time_compare(provided, context_token(work, payload=payload))
    else:
        # Допускаем POST формы P1 только при отсутствии наследуемых критериев P2.
        valid = not any(payload.values())
    return payload if valid else None


def require_context_access(user, payload):
    for key, permission in (
        ("employees", "catalogs.view_employee"),
        ("equipment", "catalogs.view_equipment"),
    ):
        if payload[key] and not user.has_perm(permission):
            raise PermissionDenied


def inherited_criteria(payload):
    result = deepcopy(payload)
    result.pop("action", None)
    result.pop("personnel_effective_on", None)
    for key in ("systems", "discrepancies"):
        result[key + "_origin"] = "context" if result[key] else None
    for subject in result["subjects"]:
        subject["origin"] = "context"
    for collection in ("employees", "equipment"):
        for row in result[collection]:
            row["origin"] = "context"
            for item in row["subjects"]:
                item["origin"] = "context"
    return result


@contextmanager
def prepared_context_originals(form, user):
    """Передаём изменяемый словарь ещё не опубликованных файлов.

    None означает ошибку подготовки, пустой словарь — отсутствие новых файлов.
    При выходе удаляем только оставшиеся в словаре файлы.
    """
    prepared = {}
    try:
        try:
            for slot, child in form.inline_uploads.items():
                if child.is_bound:
                    prepared[slot] = prepare_original(child, user)
        except OSError as error:
            log_original_failure("Prepare original", error)
            form.add_error(
                None,
                "Регистрация не подтверждена. Проверьте архив перед повтором и выберите файл повторно.",
            )
            yield None
        else:
            yield prepared
    finally:
        # Конкурентное изменение состояния может отклонить действие до регистрации.
        # Перед попыткой регистрации очищаем список подготовленных файлов;
        # при неопределённом исходе SQL удаление запрещено.
        for doc in prepared.values():
            discard_unpublished_original(doc)


def register_context_originals(form, prepared, work=None, *, checked_context=None):
    """Публикует оригиналы внутри транзакции рабочего действия.

    Вызывающий код проверяет результат подготовки (None — ошибка) и,
    при наличии работы, удерживает блокировку и передаёт проверенный контекст.
    Перед первой попыткой публикации потребляет словарь prepared (clear):
    даже при неопределённом исходе SQL файлы больше нельзя удалять автоматически.
    """
    data = form.cleaned_data
    values = {
        "basis": data.get("basis"),
        "result_documents": list(data.get("result_documents") or ()),
        "documents": list(data.get("documents") or ()),
    }
    if not prepared:
        return values
    context = {
        name: getattr(work, name) if work is not None else data[name]
        for name in (
            "direction",
            "operation_kind",
            "period_start",
            "period_end",
            "organizations",
            "departments",
        )
    }
    if work is not None:
        if checked_context is None:
            raise ValueError("Verified work context required for publication")
        context["card_context_v2"] = checked_context
        for name in ("organizations", "departments"):
            context[name] = context[name].all()
    if work is None and getattr(form, "card_payload", None):
        context["card_context_v2"] = inherited_criteria(form.card_payload)
    if context.get("card_context_v2"):
        require_context_access(
            next(iter(prepared.values())).registrar, context["card_context_v2"]
        )
    contexts = {}
    try:
        for slot, doc in prepared.items():
            contexts[slot] = dict(context)
            if "card_context_v2" in context:
                contexts[slot]["card_context_v2"] = subset_context(
                    context["card_context_v2"],
                    form.inline_uploads[slot].cleaned_data.get("address_subset"),
                    doc.registrar,
                )
    except ValidationError as error:
        form.add_error(None, error)
        return None
    uploads = list(prepared.items())
    prepared.clear()  # Начинается публикация; автоматическое удаление запрещено.
    try:
        with transaction.atomic():
            for slot, doc in uploads:
                register_original(
                    form.inline_uploads[slot],
                    doc,
                    context=contexts[slot],
                    savepoint=False,
                )
                if slot == "basis":
                    values[slot] = doc
                else:
                    values[slot].append(doc)
    except DatabaseError as error:
        log_original_failure(
            "Register context originals", error, work_id=work.pk if work else None
        )
        form.add_error(
            None,
            "Регистрация не подтверждена. Проверьте архив перед повтором и выберите файл повторно.",
        )
        return None
    return values


def link_originals(work, documents, purpose):
    """Добавляет текущие связи открытой работы под блокировкой строки Work."""
    if not work.is_open:
        return
    document_ids = list(dict.fromkeys(doc.pk for doc in documents))
    if not document_ids:
        return
    existing = set(
        WorkDocument.objects.filter(
            work=work, purpose=purpose, document_id__in=document_ids
        ).values_list("document_id", flat=True)
    )
    WorkDocument.objects.bulk_create(
        [
            WorkDocument(work=work, document_id=pk, purpose=purpose)
            for pk in document_ids
            if pk not in existing
        ]
    )
