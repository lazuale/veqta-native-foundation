"""Однозначные подписи объектов карточки, доступных по правам."""

from .models import Employee


def address_label(obj):
    if isinstance(obj, Employee):
        parts = (obj.full_name, obj.personnel_number)
    else:
        parts = (obj.name, obj.gov_number, obj.inv_number)
    return " · ".join(
        value
        for value in (*parts, obj.organization.name if obj.organization else "")
        if value
    )
