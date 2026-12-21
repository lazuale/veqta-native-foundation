from shared.naming import context_parts


def work_name(
    operation, direction, organizations, sites, start, end, *, registry=False
):
    """Порядок частей совпадает в сохранённой карточке и предпросмотре."""
    return " — ".join(
        [
            f"{operation.name}{' · ' if registry else ' '}{direction.name}",
            *context_parts(
                organizations,
                sites,
                None if registry else start,
                None if registry else end,
            ),
        ]
    )
