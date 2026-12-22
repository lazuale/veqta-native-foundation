"""Снимки реквизитов и разница для фактической истории."""

from datetime import UTC, datetime


def current_values(obj, names):
    """Снимок реквизитов для журнала изменений: ID, даты и моменты в UTC."""
    return {name: canonical_value(getattr(obj, name)) for name in names}


def canonical_value(value):
    """Единое представление реквизитов модели и исходных значений ModelForm."""
    if hasattr(value, "all"):
        return sorted(value.values_list("pk", flat=True))
    if isinstance(value, list):
        return sorted(getattr(item, "pk", item) for item in value)
    if hasattr(value, "pk"):
        return value.pk
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def changed_values(before, after):
    """В историю попадают только изменившиеся поля в формате before/after."""
    return {
        name: {"before": before[name], "after": value}
        for name, value in after.items()
        if before[name] != value
    }
