"""Привязка оригиналов к действию в рабочем процессе."""

from contextlib import contextmanager

from django.db import DatabaseError, transaction

from documents.originals import (
    discard_unpublished_original,
    log_original_failure,
    prepare_original,
    register_original,
)

from .models import WorkDocument


@contextmanager
def prepared_context_originals(form, user):
    """Удаляем только заведомо новые файлы, для которых не начиналась публикация в БД."""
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


def register_context_originals(form, prepared, work=None):
    """Публикует оригиналы с актуальным контекстом внутри транзакции рабочего действия."""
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
        for name in ("organizations", "departments"):
            context[name] = context[name].all()
    uploads = list(prepared.items())
    prepared.clear()  # Начинается публикация; автоматическое удаление запрещено.
    try:
        with transaction.atomic():
            for slot, doc in uploads:
                register_original(form.inline_uploads[slot], doc, context=context)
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
