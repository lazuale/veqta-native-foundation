"""Единый контракт классификации работ и документов."""

from django.core.exceptions import ValidationError


def validate_category(direction, operation, *, retained=False):
    if direction is None or (not direction.is_active and not retained):
        raise ValidationError("Выберите активное направление.")
    if direction.allows_direct:
        if operation is not None:
            raise ValidationError("Для этого направления вид операции не выбирается.")
    elif operation is None or (not operation.is_active and not retained):
        raise ValidationError("Выберите активный вид операции.")
    elif operation.direction_id != direction.pk:
        raise ValidationError("Вид операции не относится к выбранному направлению.")


def category_name(direction, operation, *, registry=False):
    if operation is None:
        return direction.name
    return f"{operation.name}{' · ' if registry else ' '}{direction.name}"
