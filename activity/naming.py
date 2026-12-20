from shared.naming import context_parts


def work_name(operation, direction, organizations, sites, start, end):
    """Порядок частей совпадает в сохранённой карточке и предпросмотре."""
    return " — ".join(
        [
            f"{operation.name} {direction.name}",
            *context_parts(organizations, sites, start, end),
        ]
    )
