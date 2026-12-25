from catalogs.classification import category_name
from shared.naming import context_parts


def work_name(
    operation, direction, organizations, departments, start, end, *, registry=False
):
    """Порядок частей совпадает в сохранённой карточке и предпросмотре."""
    return " — ".join(
        [
            category_name(direction, operation, registry=registry),
            *context_parts(
                organizations,
                departments,
                None if registry else start,
                None if registry else end,
            ),
        ]
    )
