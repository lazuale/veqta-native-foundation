from shared.naming import context_parts


def work_name(
    operation, direction, organizations, departments, start, end, *, registry=False
):
    """Порядок частей совпадает в сохранённой карточке и предпросмотре."""
    return " — ".join(
        [
            f"{operation.name}{' · ' if registry else ' '}{direction.name}",
            *context_parts(
                organizations,
                departments,
                None if registry else start,
                None if registry else end,
            ),
        ]
    )
