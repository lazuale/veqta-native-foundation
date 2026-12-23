"""Разрешаем табельные номера и ФИО в пределах выбранной организации."""

from collections import defaultdict

from django.core.exceptions import ValidationError
from django.db.models import Q, Value
from django.db.models.functions import Lower, Replace

from catalogs.scope import descendants

from .queries import eligible


def normalized(value):
    return " ".join(value.casefold().replace("ё", "е").split())


def search(req, query):
    """Поиск в БД, а не загрузка всего кадрового справочника в браузер."""
    name_match = Q()
    for token in normalized(query).split():
        name_match &= Q(search_name__contains=token)
    return (
        eligible(req)
        .annotate(search_name=Replace(Lower("full_name"), Value("ё"), Value("е")))
        .filter(name_match | Q(personnel_number__icontains=query.strip()))
        .order_by("full_name", "pk")[:40]
    )


def resolve(req, data):
    people = eligible(req)
    selected = set(data["employee_ids"])
    if people.filter(pk__in=selected).count() != len(selected):
        raise ValidationError("В выбранном списке есть недоступные сотрудники.")
    if data["group"]:
        group = people
        if data["position"]:
            group = group.filter(position_id=data["position"])
        if data["department"]:
            group = group.filter(department_id__in=descendants(int(data["department"])))
        selected.update(group.values_list("pk", flat=True))
    raw_lines = [
        normalized(line) for line in data["paste"].splitlines() if line.strip()
    ]
    lines = list(dict.fromkeys(raw_lines))
    ambiguous, missing = [], []
    choices = data.get("resolved_ids", set())
    if lines:
        lookup = defaultdict(dict)
        for person in people.iterator(chunk_size=2000):
            for key in {
                normalized(person.full_name),
                normalized(person.personnel_number),
            }:
                lookup[key][person.pk] = person
        for line in lines:
            matches = list(lookup[line].values())
            if len(matches) == 1:
                selected.add(matches[0].pk)
            elif matches:
                chosen = [person for person in matches if person.pk in choices]
                if len(chosen) == 1:
                    selected.add(chosen[0].pk)
                else:
                    ambiguous.append((line, matches))
            else:
                missing.append(line)
    excluded = data["excluded_ids"]
    selected.difference_update(excluded)
    ambiguous = [
        (line, [person for person in matches if person.pk not in excluded])
        for line, matches in ambiguous
    ]
    return (
        selected,
        [(line, matches) for line, matches in ambiguous if matches],
        missing,
        len(raw_lines) - len(lines),
    )
