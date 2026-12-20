"""Единое формирование отображаемых названий объектов и предпросмотра в формах."""

from calendar import monthrange


def context_parts(organizations, sites, start, end):
    """Общие части названия: первое имя + число остальных, затем период."""
    parts = []
    for values in (organizations, sites):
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


def work_name(operation, direction, organizations, sites, start, end):
    """Порядок частей совпадает в сохранённой карточке и предпросмотре."""
    return " — ".join(
        [
            f"{operation.name} {direction.name}",
            *context_parts(organizations, sites, start, end),
        ]
    )


def document_name(
    kind, number, document_date, organizations, sites, start, end, original_name
):
    """Если номера нет, исходное имя файла помогает отличать оригиналы."""
    label = kind.name
    if number:
        label += f" № {number}"
    parts = [label]
    if document_date:
        parts.append(document_date.strftime("%d.%m.%Y"))
    parts += context_parts(organizations, sites, start, end)
    if not number and original_name:
        parts.append(original_name)
    return " — ".join(parts)
