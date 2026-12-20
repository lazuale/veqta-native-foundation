"""Права на заявки СИЗ поверх Django auth."""

from django.core.exceptions import PermissionDenied

from shared.access import can_view_or_change


def has_read(user):
    return can_view_or_change(user, "workwear", "workwearrequest")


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
            "catalogs.view_employee",
            "catalogs.view_workwearitem",
        )
    )


def require_select(user):
    if not can_select(user):
        raise PermissionDenied
