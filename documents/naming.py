from shared.naming import context_parts


def document_name(
    kind, number, document_date, organizations, departments, start, end, original_name
):
    """Если номера нет, исходное имя файла помогает отличать оригиналы."""
    label = kind.name
    if number:
        label += f" № {number}"
    parts = [label]
    if document_date:
        parts.append(document_date.strftime("%d.%m.%Y"))
    parts += context_parts(organizations, departments, start, end)
    if not number and original_name:
        parts.append(original_name)
    return " — ".join(parts)
