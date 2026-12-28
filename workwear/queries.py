"""Выборки и расчёт истории заявок СИЗ; без операций записи и HTTP."""

from collections import defaultdict

from django.db.models import Count, Max, Q
from django.utils import timezone

from catalogs.models import Employee, current_employees
from catalogs.search import search_employees
from shared.record_numbers import parse_record_number

from .models import WorkwearLine, WorkwearRequest


def eligible(req):
    return (
        current_employees()
        .select_related("position", "department")
        .filter(organization_id=req.organization_id, organization__is_active=True)
    )


def repeat_dates(req, employee_ids, item_ids, *, as_of=None):
    """Одним запросом получаем предыдущую дату для каждой пары; черновики не учитываем."""
    as_of = as_of or req.request_date or timezone.localdate()
    history = WorkwearLine.objects.filter(
        employee_id__in=employee_ids,
        item_id__in=item_ids,
        request__registered_at__isnull=False,
        request__request_date__lte=as_of,
    ).exclude(request=req)
    if req.registered:
        history = history.filter(
            Q(request__request_date__lt=as_of)
            | Q(
                request__request_date=as_of,
                request__registered_at__lt=req.registered_at,
            )
            | Q(
                request__request_date=as_of,
                request__registered_at=req.registered_at,
                request_id__lt=req.pk,
            )
        )
    dates = (
        history.order_by()
        .values("employee_id", "item_id")
        .annotate(previous=Max("request__request_date"))
    )
    return {(row["employee_id"], row["item_id"]): row["previous"] for row in dates}


def remaining_days(interval, as_of, previous):
    return max(0, interval - (as_of - previous).days) if previous else 0


def repeat_warnings(req, pairs, as_of):
    previous = repeat_dates(
        req,
        {employee for employee, _, _ in pairs},
        {item for _, item, _ in pairs},
        as_of=as_of,
    )
    warnings = {}
    for employee, item, interval in pairs:
        key = (employee, item)
        remaining = remaining_days(interval, as_of, previous.get(key))
        if remaining:
            warnings[key] = remaining
    return previous, warnings


def inspect_selection(req, people, items):
    """Только чтение: существующие пары отдельно от новых повторных запросов."""
    employee_ids = {person.pk for person in people}
    item_ids = {item.pk for item in items}
    existing = set(
        req.lines.filter(
            employee_id__in=employee_ids, item_id__in=item_ids
        ).values_list("employee_id", "item_id")
    )
    previous = repeat_dates(req, employee_ids, item_ids)
    as_of = req.request_date or timezone.localdate()
    result = {}
    for person in people:
        already, repeated = [], []
        for item in items:
            pair = (person.pk, item.pk)
            if pair in existing:
                already.append(item.name)
            elif pair in previous:
                remaining = remaining_days(item.interval_days, as_of, previous[pair])
                if remaining > 0:
                    repeated.append(
                        {
                            "item": item.name,
                            "previous": previous[pair],
                            "remaining": remaining,
                        }
                    )
        result[person.pk] = {
            "person": person,
            "existing": already,
            "repeated": repeated,
            "new_count": len(items) - len(already),
        }
    return result


def registry_queryset(data):
    """Фильтр списка заявок и агрегаты; None означает невалидный фильтр."""
    requests = WorkwearRequest.objects.select_related("organization", "created_by")
    if data is not None:
        if data["organization"]:
            requests = requests.filter(organization=data["organization"])
        if data["status"]:
            requests = requests.filter(registered_at__isnull=data["status"] == "draft")
        if data["q"]:
            q = data["q"]
            matching_lines = WorkwearLine.objects.filter(
                employee_id__in=search_employees(Employee.objects.all(), q)
                .order_by()
                .values("pk")
            ).values("request_id")
            condition = Q(pk__in=matching_lines)
            parsed = parse_record_number(q)
            if parsed is not None:
                kind, pk = parsed
                if kind is None:
                    condition |= Q(pk=pk)
                else:
                    condition = Q(pk=pk if kind in ("", "заявка") else 0)
            requests = requests.filter(condition)
    else:
        requests = requests.none()
    requests = requests.annotate(
        employee_count=Count("lines__employee", distinct=True),
        line_count=Count("lines"),
    ).order_by("-created_at", "-pk")
    return requests


def request_queryset():
    return WorkwearRequest.objects.select_related(
        "organization", "created_by", "registered_by"
    )


def request_pairs(req):
    return list(req.lines.values_list("employee_id", "item_id", "item__interval_days"))


def card_people(req, repeat_only):
    """Получает участников и расчёт предупреждений, не выполняя пагинацию."""
    people = (
        Employee.objects.select_related("position", "department")
        .filter(workwearline__request=req)
        .distinct()
        .order_by("full_name", "pk")
    )
    pairs = request_pairs(req)
    as_of = req.request_date or timezone.localdate()
    previous, warnings = repeat_warnings(req, pairs, as_of)
    if repeat_only:
        people = people.filter(pk__in={employee for employee, _ in warnings})
    return people, pairs, previous, warnings


def card_rows(req, members, previous, warnings):
    """Подгружает позиции только для текущей страницы участников."""
    lines = list(
        req.lines.filter(employee_id__in=[employee.pk for employee in members])
        .select_related("item")
        .order_by("employee_id", "item__name", "pk")
    )
    grouped = defaultdict(list)
    for line in lines:
        key = (line.employee_id, line.item_id)
        line.previous_date = previous.get(key)
        line.remaining_days = warnings.get(key, 0)
        grouped[line.employee_id].append(line)
    return [(employee, grouped[employee.pk]) for employee in members]


def employee_history_queryset(employee):
    return (
        WorkwearLine.objects.filter(
            employee=employee, request__registered_at__isnull=False
        )
        .select_related("request__organization", "item")
        .order_by("-request__request_date", "-request_id", "item__name")
    )
