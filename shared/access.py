from django.core.exceptions import PermissionDenied


def require(allowed):
    if not allowed:
        raise PermissionDenied


def can_view_or_change(user, app_label, model_name):
    """Штатное право изменения сущности также даёт право её чтения."""
    return user.has_perm(f"{app_label}.view_{model_name}") or user.has_perm(
        f"{app_label}.change_{model_name}"
    )
