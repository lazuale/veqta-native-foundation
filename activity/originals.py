"""Подготовка байтов оригинала через Django Storage до короткой транзакции БД."""

import logging
from contextlib import contextmanager
from hashlib import sha256

from django.db import DatabaseError, transaction

from .models import DocumentEntry, DocumentKindOfEntry

logger = logging.getLogger(__name__)


def log_original_failure(operation, error, *, work_id=None, document_id=None):
    # Не журналируем содержимое, имена оригиналов, значения SQL и учётные данные.
    """Пишет безопасную техническую диагностику без пользовательского содержимого."""
    logger.error(
        "%s failed: %s errno=%s SQLSTATE=%s work=%s document=%s",
        operation,
        type(error).__name__,
        getattr(error, "errno", None),
        getattr(error.__cause__, "sqlstate", None),
        work_id,
        document_id,
    )


def prepare_original(form, user, previous=None):
    """Записывает и перечитывает байты до SQL-публикации; возвращает несохранённый Document."""
    upload = form.cleaned_data["file"]
    digest = sha256()
    size = 0
    for chunk in upload.chunks():
        digest.update(chunk)
        size += len(chunk)
    upload.seek(0)
    doc = form.save(commit=False)
    doc.registrar = user
    doc.supersedes = previous
    doc.original_name = upload.name
    doc.sha256 = digest.hexdigest()
    doc.size_bytes = size
    doc.file.save(upload.name, upload, save=False)
    copied = sha256()
    copied_size = 0
    with doc.file.open("rb") as stored:
        for chunk in iter(lambda: stored.read(1024 * 1024), b""):
            copied.update(chunk)
            copied_size += len(chunk)
    if copied_size != size or copied.hexdigest() != doc.sha256:
        raise OSError("Stored original differs from upload")
    return doc


def register_original(form, doc):
    """Публикует документ, связи формы и факт регистрации одной SQL-транзакцией."""
    with transaction.atomic():
        doc.save()
        form.save_m2m()
        DocumentEntry.objects.create(
            document=doc, actor=doc.registrar, kind=DocumentKindOfEntry.REGISTERED
        )
    return doc


def store_original(form, user, previous=None):
    """Самостоятельная регистрация в архиве, независимо от последующей привязки."""
    return register_original(form, prepare_original(form, user, previous))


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
            try:
                doc.file.delete(save=False)
            except OSError as error:
                log_original_failure("Discard unpublished original", error)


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
            "period_start",
            "period_end",
            "organizations",
            "sites",
        )
    }
    uploads = list(prepared.items())
    prepared.clear()  # Начинается публикация; автоматическое удаление запрещено.
    try:
        with transaction.atomic():
            for slot, doc in uploads:
                for name in ("direction", "period_start", "period_end"):
                    setattr(doc, name, context[name])
                register_original(form.inline_uploads[slot], doc)
                for name in ("organizations", "sites"):
                    selected = context[name]
                    getattr(doc, name).set(
                        selected.all() if work is not None else selected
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
