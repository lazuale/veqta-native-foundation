"""Снимки реквизитов и разница для фактической истории."""

from datetime import UTC, datetime


def current_values(obj, names):
    """Снимок реквизитов для журнала изменений: ID, даты и моменты в UTC."""
    values = {}
    for name in names:
        value = getattr(obj, name)
        if hasattr(value, "all"):
            values[name] = sorted(value.values_list("pk", flat=True))
        elif hasattr(value, "pk"):
            values[name] = value.pk
        elif isinstance(value, datetime):
            values[name] = value.astimezone(UTC).isoformat()
        elif hasattr(value, "isoformat"):
            values[name] = value.isoformat()
        else:
            values[name] = value
    return values


def changed_values(before, after):
    """В историю попадают только изменившиеся поля в формате before/after."""
    return {
        name: {"before": before[name], "after": value}
        for name, value in after.items()
        if before[name] != value
    }
