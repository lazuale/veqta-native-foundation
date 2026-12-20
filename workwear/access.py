"""Права на заявки СИЗ поверх Django auth."""

from django.core.exceptions import PermissionDenied


def has_read(user):
    return user.has_perm("workwear.view_workwearrequest") or user.has_perm(
        "workwear.change_workwearrequest"
    )


def require_read(user):
    if not has_read(user):
        raise PermissionDenied


def require_change(user):
    if not user.has_perm("workwear.change_workwearrequest"):
        raise PermissionDenied


def can_select(user):
    return user.has_perms(
        (
            "workwear.change_workwearrequest",
            "personnel.view_employee",
            "workwear.view_workwearitem",
        )
    )


def require_select(user):
    if not can_select(user):
        raise PermissionDenied
