from calendar import monthrange


def context_parts(organizations, departments, start, end):
    """Общие части названия: первое имя + число остальных, затем период."""
    parts = []
    for values in (organizations, departments):
        names = sorted((item.name for item in values), key=str.casefold)
        if names:
            parts.append(names[0] + (f" +{len(names) - 1}" if len(names) > 1 else ""))
    if start and end:
        if (
            start.year == end.year
            and start.month == end.month
            and start.day == 1
            and end.day == monthrange(end.year, end.month)[1]
        ):
            parts.append(start.strftime("%m.%Y"))
        else:
            parts.append(f"{start:%d.%m.%Y}–{end:%d.%m.%Y}")
    return parts
