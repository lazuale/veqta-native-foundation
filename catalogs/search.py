"""Shared, subject-aware lookup on an already authorized queryset."""

import re
from itertools import permutations

from django.db.models import Case, IntegerField, Q, Value, When

from shared.search import normalize, normalized_field


def name_pattern(tokens):
    # Escape the user input; only our word boundaries and prefix rules are regex.
    return r"(^|\s)" + r"\S*(\s+\S+)*\s+".join(map(re.escape, tokens))


def search_employees(qs, query):
    """One-token name search is surname-only; multi-token search refines FIO."""
    term = normalize(query)
    if not term:
        return qs
    tokens = term.split()
    number = query.strip()
    # A single token containing a digit is a personnel identifier, not a surname.
    # Keep the number lookup independent of FIO regex evaluation and ranking.
    if len(tokens) == 1 and any(char.isdigit() for char in number):
        return (
            qs.filter(personnel_number__icontains=number)
            .alias(
                lookup_rank=Case(
                    When(personnel_number__iexact=number, then=Value(0)),
                    When(personnel_number__istartswith=number, then=Value(1)),
                    default=Value(2),
                    output_field=IntegerField(),
                )
            )
            .order_by("lookup_rank", "full_name", "pk")
        )
    qs = qs.alias(lookup_name=normalized_field("full_name"))
    surname = r"^\s*" + re.escape(tokens[0])
    if len(tokens) == 1:
        match = Q(lookup_name__regex=surname)
        surname_exact = Q(lookup_name__regex=surname + r"(\s|$)")
        ranks = [When(surname_exact, then=Value(2))]
    else:
        # Preserve multi-token lookup in any order (up to standard three-part FIO).
        orders = permutations(tokens) if len(tokens) <= 3 else [tokens]
        patterns = [name_pattern(order) for order in orders]
        # Keep the existing separate regexes for unbounded Admin inputs.
        if len(term) <= 200:
            patterns = ["|".join(patterns)]
        match = Q()
        for pattern in patterns:
            match |= Q(lookup_name__regex=pattern)
        ordered = Q(lookup_name__regex=r"^\s*" + r"\S*\s+".join(map(re.escape, tokens)))
        ranks = [When(ordered, then=Value(2))]
    number_match = Q(personnel_number__icontains=number)
    return (
        qs.filter(match | number_match)
        .alias(
            lookup_rank=Case(
                When(personnel_number__iexact=number, then=Value(0)),
                When(lookup_name=term, then=Value(1)),
                *ranks,
                When(match, then=Value(3)),
                default=Value(4),
                output_field=IntegerField(),
            )
        )
        .order_by("lookup_rank", "full_name", "pk")
    )


def search_equipment(qs, query):
    term = normalize(query)
    if not term:
        return qs
    qs = qs.alias(lookup_name=normalized_field("name"))
    name_match = Q()
    for token in term.split():
        name_match &= Q(lookup_name__contains=token)
    number = query.strip()
    return (
        qs.filter(
            name_match
            | Q(gov_number__icontains=number)
            | Q(inv_number__icontains=number)
        )
        .alias(
            lookup_rank=Case(
                When(
                    Q(gov_number__iexact=number) | Q(inv_number__iexact=number),
                    then=Value(0),
                ),
                When(
                    Q(gov_number__istartswith=number)
                    | Q(inv_number__istartswith=number),
                    then=Value(1),
                ),
                When(
                    Q(gov_number__icontains=number) | Q(inv_number__icontains=number),
                    then=Value(2),
                ),
                When(lookup_name=term, then=Value(3)),
                default=Value(4),
                output_field=IntegerField(),
            )
        )
        .order_by("lookup_rank", "name", "pk")
    )
