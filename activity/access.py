"""Предметные права работы поверх Django auth."""

from django.contrib.auth import get_user_model


def can_read_work(user):
    """Изменение работы подразумевает право читать реестр и карточки."""
    return user.has_perm("activity.view_work") or user.has_perm("activity.change_work")


def can_manage(user, work):
    """Ответственный или руководитель с базовым правом изменения работы."""
    return user.has_perm("activity.change_work") and (
        work.assignee_id == user.pk or user.has_perm("activity.manage_work")
    )


def eligible_assignees():
    """Активные сотрудники, имеющие право change_work через штатный auth."""
    return (
        get_user_model()
        .objects.with_perm("activity.change_work", is_active=True)
        .order_by("username")
    )
