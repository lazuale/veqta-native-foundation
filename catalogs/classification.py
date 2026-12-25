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


# The generic operational-accounting leaf needs its parent; these pilot leaves
# already communicate the subject without re-stating their group.
SELF_DESCRIBING_LEAVES = {
    "admission_suspension",
    "mstroi_support",
    "routes_norms",
    "personnel_operations",
    "employee_requests",
    "passages_shipments",
    "gate_support",
}


def category_name(direction, operation, *, registry=False):
    if operation is None:
        return direction.name
    if (
        getattr(operation, "code", None) in SELF_DESCRIBING_LEAVES
        or f" {direction.name.casefold()} " in f" {operation.name.casefold()} "
    ):
        return operation.name
    return f"{operation.name}{' · ' if registry else ' '}{direction.name}"
