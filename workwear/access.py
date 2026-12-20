"""Права на заявки СИЗ поверх Django auth."""

from shared.access import can_view_or_change


def can_read_workwear(user):
    """Изменение заявки подразумевает право читать реестр и карточки."""
    return can_view_or_change(user, "workwear", "workwearrequest")


def can_select(user):
    """Подбор требует изменения заявки и чтения обоих справочников."""
    return user.has_perms(
        (
            "workwear.change_workwearrequest",
            "catalogs.view_employee",
            "catalogs.view_workwearitem",
        )
    )
