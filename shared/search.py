"""Общая нормализация и поиск по наименованиям в заданной выборке."""

from django.db.models import Case, IntegerField, Q, Value, When
from django.db.models.functions import Lower, Replace


def normalize(value, *, casefold=False):
    text = value.casefold() if casefold else value.lower()
    return " ".join(text.replace("ё", "е").split())


def picker_query(value):
    term = value.strip()
    return term if 2 <= len(term) <= 200 else ""


def normalized_field(field):
    return Replace(Lower(field), Value("ё"), Value("е"))


def search_named(qs, query, fields=("name",), *, order="name"):
    """Ищет названия по пересечению слов; не предназначено для общего поиска по всем таблицам."""
    tokens = normalize(query).split()
    if not tokens:
        return qs
    aliases = {
        f"lookup_field_{index}": normalized_field(field)
        for index, field in enumerate(fields)
    }
    qs = qs.alias(**aliases)
    for token in tokens:
        condition = Q()
        for key in aliases:
            condition |= Q(**{key + "__contains": token})
        qs = qs.filter(condition)
    rank = Case(
        When(lookup_field_0=normalize(query), then=Value(0)),
        When(lookup_field_0__startswith=normalize(query), then=Value(1)),
        default=Value(2),
        output_field=IntegerField(),
    )
    return qs.alias(lookup_rank=rank).order_by("lookup_rank", order, "pk")
