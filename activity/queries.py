"""ORM-выборки работ: базовая загрузка, поиск и фильтры реестра."""

from datetime import datetime, time, timedelta

from django.db.models import Count, Exists, F, OuterRef, Q, Value
from django.db.models.functions import Coalesce, Concat, TruncDate
from django.utils import timezone

from catalogs.card_queries import address_match, historical_address, related_address
from catalogs.scope import descendants
from documents.access import can_read_document
from documents.queries import document_match_ids
from shared.record_numbers import parse_record_number

from .models import (
    Request,
    RequestStatus,
    Work,
    WorkDocument,
    WorkEmployee,
    WorkEntry,
    WorkEquipment,
    WorkKind,
    WorkStatus,
    WorkSubject,
)


def work_queryset():
    """Загружает связи, используемые при отображении названия и ответственного."""
    return Work.objects.select_related(
        "assignee", "creator", "direction", "operation_kind"
    ).prefetch_related("organizations", "departments")


def related_works(document):
    """Текущие и исторические ссылки без размножения строк работы."""
    attached = (
        WorkDocument.objects.filter(document=document).order_by().values("work_id")
    )
    recorded = WorkEntry.objects.filter(documents=document).order_by().values("work_id")
    return (
        work_queryset()
        .filter(pk__in=attached.union(recorded, all=True))
        .order_by("-pk")
    )


def document_work_match(term):
    """Множество работ по документам: некоррелированное полусоединение."""
    docs = document_match_ids(term)
    attached = (
        WorkDocument.objects.filter(document_id__in=docs).order_by().values("work_id")
    )
    recorded = WorkEntry.objects.filter(documents__in=docs).order_by().values("work_id")
    return Q(pk__in=attached.union(recorded, all=True))


def work_search(qs, term, include_documents):
    """Поиск по реквизитам и независимым связям через EXISTS."""
    parsed = parse_record_number(term)
    if parsed is not None and parsed[0] is not None:
        kind, pk = parsed
        if kind in ("", "работа"):
            return qs.filter(pk=pk).annotate(direct_match=Value(True))
        if kind != "документ" or not include_documents:
            return qs.none()
        # Явный номер документа ищет только разрешённые связи с оригиналом.
        return qs.filter(document_work_match(term)).annotate(document_match=Value(True))
    number_match = Q(pk=parsed[1]) if parsed is not None else Q()
    organizations = Work.organizations.through.objects.filter(
        work_id=OuterRef("pk"), organization__name__icontains=term
    )
    departments = Work.departments.through.objects.filter(
        work_id=OuterRef("pk"), department__name__icontains=term
    )
    history = WorkEntry.objects.filter(work_id=OuterRef("pk"), text__icontains=term)
    qs = qs.alias(heading=Concat("operation_kind__name", Value(" "), "direction__name"))
    qs = qs.annotate(
        direct_match=Coalesce(
            number_match
            | Q(heading__icontains=term)
            | Q(direction__name__icontains=term)
            | Q(operation_kind__name__icontains=term)
            | Q(description__icontains=term)
            | Q(Exists(organizations))
            | Q(Exists(departments)),
            Value(False),
        ),
        history_match=Exists(history),
    )
    matches = Q(direct_match=True) | Q(history_match=True)
    if include_documents:
        qs = qs.annotate(document_match=document_work_match(term))
        matches |= Q(document_match=True)
    return qs.filter(matches)


def work_filters(qs, data, user):
    """Пересечение применённых фильтров; ожидание ответа вычисляется через Exists."""
    today = timezone.localdate()
    now = timezone.now()
    if data.get("scope") != "all":
        qs = qs.filter(assignee=user)
    status = data.get("status") or WorkStatus.OPEN
    if status != "all":
        qs = qs.filter(status=status)
    for field in ("direction", "operation_kind", "assignee", "priority"):
        if data.get(field):
            qs = qs.filter(**{field: data[field]})
    if data.get("organization"):
        qs = qs.filter(organizations=data["organization"])
    if data.get("department"):
        qs = qs.filter(
            departments__in=descendants(
                data["department"].pk, exact=data.get("department_exact", False)
            )
        )
    subject = data.get("subject_code")
    addressed = False
    for target, model in (("employee", WorkEmployee), ("equipment", WorkEquipment)):
        if data.get(target + "_id"):
            addressed = True
            mode = data.get("address_mode")
            kwargs = {
                "object_id": data[target + "_id"],
                "subject": subject,
                "start": data.get("period_start"),
                "end": data.get("period_end"),
                "organization": getattr(data.get("address_organization"), "pk", None),
                "department": getattr(data.get("address_department"), "pk", None),
            }
            if mode == "historical":
                qs = qs.filter(historical_address(WorkEntry, "work", target, **kwargs))
            else:
                matcher = related_address if mode == "related" else address_match
                qs = qs.filter(
                    matcher(model, "work", target, confirmed=False, **kwargs)
                )
                if mode == "related" and subject:
                    qs = qs.filter(
                        Exists(
                            WorkSubject.objects.filter(
                                work_id=OuterRef("pk"), code=subject
                            )
                        )
                    )
    if subject and not addressed:
        qs = qs.filter(
            Exists(WorkSubject.objects.filter(work_id=OuterRef("pk"), code=subject))
        )
    if data.get("systems"):
        values = [data["systems"], "both"] if data["systems"] != "both" else ["both"]
        qs = qs.filter(systems__in=values)
    if data.get("discrepancy"):
        qs = qs.filter(discrepancies__contains=[data["discrepancy"]])
    if data.get("action"):
        qs = qs.filter(action=data["action"])
    if not addressed and data.get("period_start"):
        qs = qs.filter(period_end__gte=data["period_start"])
    if not addressed and data.get("period_end"):
        qs = qs.filter(period_start__lte=data["period_end"])
    pending = Request.objects.filter(
        work_id=OuterRef("pk"), status=RequestStatus.PENDING
    )
    qs = qs.annotate(waiting=Exists(pending))
    focus = data.get("focus")
    if focus == "unassigned":
        qs = qs.filter(status=WorkStatus.OPEN, assignee__isnull=True)
    elif focus == "overdue":
        qs = qs.filter(status=WorkStatus.OPEN, due_date__lt=today)
    elif focus == "today":
        qs = qs.filter(status=WorkStatus.OPEN, due_date=today)
    elif focus == "waiting":
        qs = qs.filter(status=WorkStatus.OPEN, waiting=True)
    elif focus == "attention":
        qs = qs.filter(status=WorkStatus.OPEN, next_check_at__lte=now)
    elif focus == "no_due":
        qs = qs.filter(status=WorkStatus.OPEN, due_date__isnull=True)
    if data.get("q"):
        qs = work_search(qs, data["q"], can_read_document(user))
    return qs.distinct()


def control_charts(base, opened, today):
    """Три агрегата по той же выборке работ; дни считаются в местном времени."""
    directions = list(
        opened.order_by()
        .values("direction_id", name=F("direction__name"))
        .annotate(
            opened=Count("pk", distinct=True),
            overdue=Count("pk", filter=Q(due_date__lt=today), distinct=True),
        )
        .order_by("-opened", "direction_id")
    )
    first = today - timedelta(days=13)
    zone = timezone.get_current_timezone()
    start = datetime.combine(first, time.min, tzinfo=zone)
    end = datetime.combine(today + timedelta(days=1), time.min, tzinfo=zone)
    registered = dict(
        base.filter(created_at__gte=start, created_at__lt=end)
        .order_by()
        .annotate(day=TruncDate("created_at", tzinfo=zone))
        .values("day")
        .annotate(total=Count("pk", distinct=True))
        .values_list("day", "total")
    )
    # Завершения — записанные факты, включая повторные после возобновления.
    completed = dict(
        WorkEntry.objects.filter(
            work__in=base,
            kind=WorkKind.COMPLETED,
            recorded_at__gte=start,
            recorded_at__lt=end,
        )
        .order_by()
        .annotate(day=TruncDate("recorded_at", tzinfo=zone))
        .values("day")
        .annotate(total=Count("pk"))
        .values_list("day", "total")
    )
    days = [first + timedelta(days=i) for i in range(14)]
    return directions, [
        {
            "day": day.isoformat(),
            "label": day.strftime("%d.%m"),
            "registered": registered.get(day, 0),
            "completed": completed.get(day, 0),
        }
        for day in days
    ]


def control_data(filters, now, selected):
    """Сводка и детализация контроля в одной области фильтрации."""
    today = timezone.localdate(now)
    base = Work.objects.all()
    params = {}
    if filters is not None:
        for field in ("direction", "operation_kind", "organization"):
            value = filters.get(field)
            if value:
                base = base.filter(
                    **{"organizations" if field == "organization" else field: value}
                )
                params[field] = value.pk
        if filters.get("subject_code"):
            code = filters["subject_code"]
            base = base.filter(
                Exists(WorkSubject.objects.filter(work_id=OuterRef("pk"), code=code))
            )
            params["subject_code"] = code
    else:
        base = base.none()
    base = base.distinct()
    completion_rows = []
    if filters is not None:
        if filters.get("completed_from") and filters.get("completed_to"):
            completion_rows = completion_responsibility(base, filters)
        if filters.get("assignee"):
            base = base.filter(assignee=filters["assignee"])
            params["assignee"] = filters["assignee"].pk
    opened = base.filter(status=WorkStatus.OPEN)
    pending = Request.objects.filter(status=RequestStatus.PENDING, work__in=opened)

    # Две независимые агрегации: запросы не умножают количество работ.
    is_open = Q(status=WorkStatus.OPEN)
    waiting = Exists(
        Request.objects.filter(work_id=OuterRef("pk"), status=RequestStatus.PENDING)
    )
    work_counts = base.annotate(awaiting=waiting).aggregate(
        opened=Count("pk", filter=is_open),
        waiting=Count("pk", filter=is_open & Q(awaiting=True)),
        unassigned=Count("pk", filter=is_open & Q(assignee__isnull=True)),
        overdue=Count("pk", filter=is_open & Q(due_date__lt=today)),
        today=Count("pk", filter=is_open & Q(due_date=today)),
        attention=Count("pk", filter=is_open & Q(next_check_at__lte=now)),
        no_due=Count("pk", filter=is_open & Q(due_date__isnull=True)),
        completed=Count("pk", filter=Q(status=WorkStatus.COMPLETED)),
    )
    request_counts = pending.aggregate(
        total=Count("pk"),
        overdue=Count("pk", filter=Q(due_date__lt=today)),
        today=Count("pk", filter=Q(due_date=today)),
        attention=Count("pk", filter=Q(next_check_at__lte=now)),
    )
    request_qs = pending.select_related(
        "work__direction", "work__operation_kind", "work__assignee"
    ).prefetch_related("work__organizations", "work__departments")
    if selected == "overdue":
        request_qs = request_qs.filter(due_date__lt=today)
    elif selected == "today":
        request_qs = request_qs.filter(due_date=today)
    elif selected == "attention":
        request_qs = request_qs.filter(next_check_at__lte=now)
    directions, trend = (
        control_charts(base, opened, today) if filters is not None else ([], [])
    )
    overdue_works = (
        opened.filter(due_date__lt=today)
        .select_related("assignee", "direction", "operation_kind")
        .prefetch_related("organizations", "departments")
        .order_by("due_date", "pk")[:10]
        if work_counts["overdue"]
        else []
    )
    return {
        "params": params,
        "completion_rows": completion_rows,
        "work_counts": work_counts,
        "request_counts": request_counts,
        "control_date": today,
        "overdue_works": overdue_works,
        "direction_rows": directions,
        "trend_rows": trend,
        "requests": request_qs.order_by("due_date", "pk"),
    }


def completion_responsibility(base, filters):
    """Unique work per historical responsible; unknown P1 is not the actor."""
    from django.contrib.auth import get_user_model
    from django.db.models import Case, CharField, When
    from django.db.models.fields.json import KeyTextTransform

    zone = timezone.get_current_timezone()
    start = datetime.combine(filters["completed_from"], time.min, tzinfo=zone)
    end = datetime.combine(
        filters["completed_to"] + timedelta(days=1), time.min, tzinfo=zone
    )
    facts = WorkEntry.objects.filter(
        work__in=base,
        kind=WorkKind.COMPLETED,
        recorded_at__gte=start,
        recorded_at__lt=end,
    ).annotate(
        responsible=Case(
            When(
                changes__has_key="assignee_at",
                then=Coalesce(
                    KeyTextTransform.from_lookup("changes__assignee_at__after"),
                    Value("unassigned"),
                ),
            ),
            default=Value("unknown"),
            output_field=CharField(),
        )
    )
    if filters.get("assignee"):
        facts = facts.filter(responsible=str(filters["assignee"].pk))
    groups = list(
        facts.order_by()
        .values("responsible")
        .annotate(
            works=Count("work_id", distinct=True),
            events=Count("pk"),
        )
    )
    ids = {int(row["responsible"]) for row in groups if row["responsible"].isdigit()}
    labels = {
        str(pk): label
        for pk, label in get_user_model()
        .objects.filter(pk__in=ids)
        .values_list("pk", "username")
    }
    labels["unassigned"] = "Не назначен при завершении"
    return [
        {**row, "name": labels.get(row["responsible"], "Неизвестный ответственный")}
        for row in groups
    ]
