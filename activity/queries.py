"""ORM-выборки работ: базовая загрузка, поиск и фильтры реестра."""

from django.db.models import Exists, OuterRef, Q, Value
from django.db.models.functions import Concat
from django.utils import timezone

from documents.access import can_read_document
from documents.models import Document
from documents.queries import document_match

from .models import Request, RequestStatus, Work, WorkDocument, WorkEntry, WorkStatus


def work_queryset():
    """Загружает связи, используемые при отображении названия и ответственного."""
    return Work.objects.select_related(
        "assignee", "creator", "direction", "operation_kind"
    ).prefetch_related("organizations", "sites")


def work_search(qs, term, include_documents):
    """Поиск по множествам ID: реквизиты, история и доступные документы."""
    direct = (
        Work.objects.annotate(
            heading=Concat("operation_kind__name", Value(" "), "direction__name")
        )
        .filter(
            Q(heading__icontains=term)
            | Q(direction__name__icontains=term)
            | Q(operation_kind__name__icontains=term)
            | Q(organizations__name__icontains=term)
            | Q(sites__name__icontains=term)
            | Q(description__icontains=term)
        )
        .order_by()
        .values("pk")
    )
    history = (
        WorkEntry.objects.filter(text__icontains=term).order_by().values("work_id")
    )
    qs = qs.annotate(direct_match=Q(pk__in=direct), history_match=Q(pk__in=history))
    matches = Q(direct_match=True) | Q(history_match=True)
    if include_documents:
        # Две независимые связи вместо OR между JOIN текущих и исторических документов.
        docs = Document.objects.filter(document_match(term)).order_by().values("pk")
        attached = (
            WorkDocument.objects.filter(document_id__in=docs)
            .order_by()
            .values("work_id")
        )
        recorded = (
            WorkEntry.objects.filter(documents__in=docs).order_by().values("work_id")
        )
        qs = qs.annotate(document_match=Q(pk__in=attached) | Q(pk__in=recorded))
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
    if data.get("site"):
        qs = qs.filter(sites=data["site"])
    if data.get("period_start"):
        qs = qs.filter(period_end__gte=data["period_start"])
    if data.get("period_end"):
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
