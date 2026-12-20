"""Штатные полномочия Django и две предметные связи с объектом: ответственный и регистратор."""

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied


def can_read_work(user):
    return user.has_perm("activity.view_work") or user.has_perm("activity.change_work")


def can_read_document(user):
    return user.has_perm("activity.view_document") or user.has_perm(
        "activity.change_document"
    )


def can_manage(user, work):
    return user.has_perm("activity.change_work") and (
        work.assignee_id == user.pk or user.has_perm("activity.manage_work")
    )


def can_correct_document(user, document):
    return user.has_perm("activity.change_document") and (
        document.registrar_id == user.pk or user.has_perm("activity.correct_archive")
    )


def require(allowed):
    if not allowed:
        raise PermissionDenied


def eligible_assignees():
    return (
        get_user_model()
        .objects.with_perm("activity.change_work", is_active=True)
        .order_by("username")
    )
