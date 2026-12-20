"""Штатные полномочия Django и две предметные связи с объектом: ответственный и регистратор."""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied


def can_read_work(user):
    """Изменение работы подразумевает право читать реестр и карточки."""
    return user.has_perm("activity.view_work") or user.has_perm("activity.change_work")


def can_read_document(user):
    """Право изменения документа тоже даёт доступ к чтению."""
    return user.has_perm("activity.view_document") or user.has_perm(
        "activity.change_document"
    )


def can_manage(user, work):
    """Ответственный или руководитель с базовым правом изменения работы."""
    return user.has_perm("activity.change_work") and (
        work.assignee_id == user.pk or user.has_perm("activity.manage_work")
    )


def can_correct_document(user, document):
    """Регистратор либо уполномоченный корректировщик с правом изменения."""
    return user.has_perm("activity.change_document") and (
        document.registrar_id == user.pk or user.has_perm("activity.correct_archive")
    )


def require(allowed):
    if not allowed:
        raise PermissionDenied


def eligible_assignees():
    """Активные сотрудники, имеющие право change_work через штатный auth."""
    return (
        get_user_model()
        .objects.with_perm("activity.change_work", is_active=True)
        .order_by("username")
    )
