"""Работа с закрытым оригиналом, без зависимости от работ."""

import logging
from hashlib import sha256

from django.core.exceptions import PermissionDenied
from django.db import DatabaseError, transaction

from catalogs.classification import validate_category

from .criteria import replace_criteria
from .history import record_registration
from .models import ContextOrigin

logger = logging.getLogger(__name__)


def log_original_failure(operation, error, *, work_id=None, document_id=None):
    """Пишет безопасную техническую диагностику без пользовательского содержимого."""
    # Не журналируем содержимое, имена оригиналов, значения SQL и учётные данные.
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
    try:
        with doc.file.open("rb") as stored:
            for chunk in iter(lambda: stored.read(1024 * 1024), b""):
                copied.update(chunk)
                copied_size += len(chunk)
        if copied_size != size or copied.hexdigest() != doc.sha256:
            raise OSError("Stored original differs from upload")
    except OSError:
        discard_unpublished_original(doc)
        raise
    return doc


def discard_unpublished_original(doc):
    """Удаляет только файл, для которого вызывающий код ещё не начинал регистрацию."""
    try:
        doc.file.delete(save=False)
    except OSError as error:
        log_original_failure("Discard unpublished original", error)


def register_original(form, doc, *, context=None, savepoint=True):
    """Публикует документ атомарно; без savepoint только при внешнем откате."""
    with transaction.atomic(savepoint=savepoint):
        if context is not None:
            for name in ("direction", "operation_kind", "period_start", "period_end"):
                setattr(doc, name, context[name])
            doc.context_origin = ContextOrigin.INHERITED
        else:
            doc.context_origin = ContextOrigin.STANDALONE
        validate_category(
            doc.direction, doc.operation_kind, retained=context is not None
        )
        doc.save()
        form.save_m2m()
        if context is not None:
            for name in ("organizations", "departments"):
                getattr(doc, name).set(context[name])
        payload = (
            context.get("card_context_v2")
            if context is not None
            else getattr(form, "card_payload", None)
        )
        if payload is not None:
            if context is not None:
                for key, permission in (
                    ("employees", "catalogs.view_employee"),
                    ("equipment", "catalogs.view_equipment"),
                ):
                    if payload[key] and not doc.registrar.has_perm(permission):
                        raise PermissionDenied
            replace_criteria(doc, payload)
        record_registration(doc)
    return doc


def store_original(form, user, previous=None, *, context=None):
    """Самостоятельная регистрация в архиве, независимо от последующей привязки."""
    return register_original(
        form, prepare_original(form, user, previous), context=context
    )


def register_from_form(form, user, previous=None, *, work_id=None, context=None):
    """Сохраняет оригинал либо оставляет форму с ошибкой и неопределённый файл на сверку."""
    try:
        return store_original(form, user, previous, context=context)
    except (OSError, DatabaseError) as error:
        log_original_failure("Register original", error, work_id=work_id)
        form.add_error(
            None,
            "Регистрация не подтверждена. Проверьте архив перед повтором. При недоступности обратитесь к администратору.",
        )
        return None
