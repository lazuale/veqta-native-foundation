"""Разрешаем табельные номера и ФИО в пределах выбранной организации."""

from collections import defaultdict

from django.core.exceptions import ValidationError

from catalogs.scope import descendants
from catalogs.search import search_employees
from shared.search import normalize

from .queries import eligible


def search(req, query):
    """Применяет общий поиск по справочнику в пределах доступных для заявки сотрудников."""
    return search_employees(eligible(req), query)[:40]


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
        normalize(line, casefold=True)
        for line in data["paste"].splitlines()
        if line.strip()
    ]
    lines = list(dict.fromkeys(raw_lines))
    ambiguous, missing = [], []
    choices = data.get("resolved_ids", set())
    if lines:
        lookup = defaultdict(dict)
        for person in people.iterator(chunk_size=2000):
            for key in {
                normalize(person.full_name, casefold=True),
                normalize(person.personnel_number, casefold=True),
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
