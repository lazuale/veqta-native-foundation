"""Представления чтения: реестры работ и документов, карточки и контроль."""

from datetime import datetime, time, timedelta
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import (
    Case,
    Count,
    Exists,
    F,
    IntegerField,
    OuterRef,
    Q,
    Value,
    When,
)
from django.db.models.functions import Concat, TruncDate
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_GET
from django.views.decorators.vary import vary_on_headers

from .access import (
    can_correct_document,
    can_manage,
    can_read_document,
    can_read_work,
    require,
)
from .forms import ControlFilter, DocumentFilter, WorkFilter
from .models import (
    Document,
    Priority,
    Request,
    RequestStatus,
    Work,
    WorkDocument,
    WorkEntry,
    WorkKind,
    WorkStatus,
)
from .view_helpers import (
    change_lines,
    document_match,
    document_queryset,
    hx_target,
    lifecycle_anchor,
    safe_list_return,
    work_queryset,
)


@login_required
@require_GET
def home(request):
    """Выбирает доступный раздел, а при наличии лишь права добавления — новую форму."""
    if can_read_work(request.user):
        return redirect("activity:work_list")
    if can_read_document(request.user):
        return redirect("activity:document_list")
    if request.user.has_perm("workwear.view_workwearrequest") or request.user.has_perm(
        "workwear.change_workwearrequest"
    ):
        return redirect("workwear:registry")
    if request.user.has_perm("activity.add_work"):
        return redirect("activity:work_create")
    if request.user.has_perm("activity.add_document"):
        return redirect("activity:document_create")
    return render(request, "activity/home.html")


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


def page_context(request, qs, size=25):
    """Штатная пагинация; ссылки формирует тег querystring в шаблоне."""
    page = Paginator(qs, size).get_page(request.GET.get("page"))
    return {
        "page": page,
        "page_numbers": list(
            page.paginator.get_elided_page_range(page.number, on_each_side=1, on_ends=1)
        ),
    }


def fragment(request):
    """Обычный GET и восстановление истории браузера возвращают полную страницу."""
    return (
        request.headers.get("HX-Request") == "true"
        and request.headers.get("HX-History-Restore-Request") != "true"
    )


@login_required
@require_GET
@vary_on_headers("HX-Request", "HX-History-Restore-Request")
def work_list(request):
    """Реестр работ; невалидный GET-фильтр даёт пустой результат."""
    require(can_read_work(request.user))
    data = request.GET.copy()
    if not data.get("scope"):
        data["scope"] = "mine"
    if not data.get("status"):
        data["status"] = WorkStatus.OPEN
    if data["status"] not in (WorkStatus.OPEN, "all"):
        data["focus"] = ""
    if data.get("focus") == "unassigned":
        data["scope"] = "all"
    form = WorkFilter(data)
    today = timezone.localdate()
    now = timezone.now()
    qs = work_queryset()
    if form.is_valid():
        qs = work_filters(qs, form.cleaned_data, request.user)
        qs = qs.annotate(
            urgent=Case(
                When(
                    Q(status=WorkStatus.OPEN)
                    & (Q(due_date__lt=today) | Q(next_check_at__lte=now)),
                    then=Value(0),
                ),
                default=Value(1),
                output_field=IntegerField(),
            ),
            importance=Case(
                When(priority=Priority.CRITICAL, then=Value(0)),
                When(priority=Priority.HIGH, then=Value(1)),
                default=Value(2),
                output_field=IntegerField(),
            ),
        )
        order = {
            "due": (F("due_date").asc(nulls_last=True), "-pk"),
            "recent": ("-created_at", "-pk"),
            "old": ("created_at", "pk"),
            "priority": ("importance", F("due_date").asc(nulls_last=True), "-pk"),
        }.get(
            form.cleaned_data["sort"],
            ("urgent", F("due_date").asc(nulls_last=True), "importance", "-pk"),
        )
        qs = qs.order_by(*order)
    else:
        qs = qs.none()
    context = {
        "form": form,
        "today": today,
        "now": now,
        "return_url": request.get_full_path(),
        **page_context(request, qs),
    }
    return render(
        request,
        "activity/work_results.html"
        if fragment(request)
        else "activity/work_list.html",
        context,
    )


@login_required
@require_GET
@vary_on_headers("HX-Request", "HX-Target", "HX-History-Restore-Request")
def work_detail(request, pk):
    """Карточка группирует текущие связи по оригиналу и отдельно показывает факты."""
    require(can_read_work(request.user))
    work = get_object_or_404(work_queryset(), pk=pk)
    show_docs = can_read_document(request.user)
    entries = work.entries.select_related("actor", "request", "corrects")
    attachments = []
    if show_docs:
        entries = entries.prefetch_related(
            "documents__organizations", "documents__sites", "documents__document_kind"
        )
        # Один оригинал может иметь два назначения, но в списке показывается один раз.
        grouped = {}
        attachment_links = (
            work.attachments.select_related("document__document_kind")
            .prefetch_related("document__organizations", "document__sites")
            .order_by("document_id", "purpose")
        )
        for link in attachment_links:
            row = grouped.setdefault(
                link.document_id, {"document": link.document, "links": []}
            )
            row["links"].append(link)
        attachments = list(grouped.values())
    result = (
        entries.filter(kind=WorkKind.COMPLETED).first()
        if work.status == WorkStatus.COMPLETED
        else None
    )
    back = safe_list_return(request, "activity:work_list")
    paging = page_context(request, entries, 20)
    change_lines(paging["page"], show_docs=show_docs)
    context = {
        "work": work,
        "card_partial": hx_target(request) == "work-card",
        "result": result,
        "show_docs": show_docs,
        "attachments": attachments,
        "result_corrections": result.corrections.select_related("actor").order_by("pk")
        if result
        else (),
        "pending": work.requests.filter(status=RequestStatus.PENDING).order_by(
            "due_date", "pk"
        ),
        "closed_requests": work.requests.exclude(status=RequestStatus.PENDING).order_by(
            "-pk"
        ),
        "manage": can_manage(request.user, work),
        "anchor": lifecycle_anchor(work),
        "back": back,
        "today": timezone.localdate(),
        "now": timezone.now(),
        **paging,
    }
    return render(
        request,
        "activity/work_card.html"
        if hx_target(request) == "work-card"
        else "activity/work_detail.html",
        context,
    )


@login_required
@require_GET
@vary_on_headers("HX-Request", "HX-History-Restore-Request")
def document_list(request):
    """Архив с фильтрами метаданных и устойчивой сортировкой по ID при равенстве."""
    require(can_read_document(request.user))
    form = DocumentFilter(request.GET)
    qs = document_queryset().order_by("-pk")
    if form.is_valid():
        data = form.cleaned_data
        for field in ("direction", "document_kind", "document_date"):
            if data.get(field):
                qs = qs.filter(**{field: data[field]})
        if data.get("organization"):
            qs = qs.filter(organizations=data["organization"])
        if data.get("site"):
            qs = qs.filter(sites=data["site"])
        if data.get("number"):
            qs = qs.filter(number__icontains=data["number"])
        if data.get("period_start"):
            qs = qs.filter(period_end__gte=data["period_start"])
        if data.get("period_end"):
            qs = qs.filter(period_start__lte=data["period_end"])
        if data.get("q"):
            qs = qs.filter(document_match(data["q"]))
        order = {
            "old": ("pk",),
            "date_desc": (F("document_date").desc(nulls_last=True), "-pk"),
            "date_asc": (F("document_date").asc(nulls_last=True), "-pk"),
        }.get(data["sort"], ("-pk",))
        qs = qs.distinct().order_by(*order)
    else:
        qs = qs.none()
    return render(
        request,
        "activity/document_results.html"
        if fragment(request)
        else "activity/document_list.html",
        {
            "form": form,
            "return_url": request.get_full_path(),
            **page_context(request, qs),
        },
    )


@login_required
@require_GET
def document_detail(request, pk):
    """Обратные ссылки из текущих связей и истории доступны с правом чтения работ."""
    require(can_read_document(request.user))
    doc = get_object_or_404(document_queryset(), pk=pk)
    works = (
        work_queryset()
        .filter(Q(attachments__document=doc) | Q(entries__documents=doc))
        .distinct()
        .order_by("-pk")
        if can_read_work(request.user)
        else ()
    )
    paging = page_context(request, doc.entries.select_related("actor"), 20)
    change_lines(paging["page"])
    return render(
        request,
        "activity/document_detail.html",
        {
            "document": doc,
            "can_correct": can_correct_document(request.user, doc),
            "back": safe_list_return(request, "activity:document_list"),
            "works": works,
            "revisions": document_queryset().filter(supersedes=doc),
            **paging,
        },
    )


def control_charts(base, opened, today):
    """Три агрегата по той же выборке работ; дни считаются в местном времени."""
    directions = list(
        opened.order_by()
        .values("direction_id", name=F("direction__name"))
        .annotate(
            opened=Count("pk", distinct=True),
            overdue=Count("pk", filter=Q(due_date__lt=today), distinct=True),
        )
        .order_by("-opened", "name", "direction_id")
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


@login_required
@require_GET
def control(request):
    """Независимые счётчики работ и запросов с детализацией тех же фильтров."""
    require(
        can_read_work(request.user) and request.user.has_perm("activity.read_control")
    )
    now = timezone.now()
    today = timezone.localdate(now)
    form = ControlFilter(request.GET)
    base = Work.objects.all()
    params = {}
    if form.is_valid():
        for field in ("direction", "organization", "assignee"):
            value = form.cleaned_data.get(field)
            if value:
                base = base.filter(
                    **{"organizations" if field == "organization" else field: value}
                )
                params[field] = value.pk
    else:
        base = base.none()
    base = base.distinct()
    opened = base.filter(status=WorkStatus.OPEN)
    pending = Request.objects.filter(status=RequestStatus.PENDING, work__in=opened)

    def work_link(**kwargs):
        return "?" + urlencode({"scope": "all", **params, **kwargs})

    def request_link(scope):
        return "?" + urlencode({**params, "requests": scope})

    # Две независимые агрегации: запросы не умножают количество работ.
    is_open = Q(status=WorkStatus.OPEN)
    work_counts = base.aggregate(
        opened=Count("pk", filter=is_open),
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
    counts = [
        ("Открытые", work_counts["opened"], work_link(status="open")),
        ("Не назначены", work_counts["unassigned"], work_link(focus="unassigned")),
        ("Просрочены", work_counts["overdue"], work_link(focus="overdue")),
        ("Срок сегодня", work_counts["today"], work_link(focus="today")),
        ("Требуют внимания", work_counts["attention"], work_link(focus="attention")),
        ("Без срока", work_counts["no_due"], work_link(focus="no_due")),
        ("Завершены", work_counts["completed"], work_link(status="completed")),
    ]
    scopes = [
        ("Ожидают ответа", request_counts["total"], request_link("pending")),
        ("Просрочены", request_counts["overdue"], request_link("overdue")),
        ("Срок сегодня", request_counts["today"], request_link("today")),
        ("Требуют внимания", request_counts["attention"], request_link("attention")),
    ]
    selected = request.GET.get("requests", "pending")
    request_qs = pending.select_related(
        "work__direction", "work__operation_kind", "work__assignee"
    ).prefetch_related("work__organizations", "work__sites")
    if selected == "overdue":
        request_qs = request_qs.filter(due_date__lt=today)
    elif selected == "today":
        request_qs = request_qs.filter(due_date=today)
    elif selected == "attention":
        request_qs = request_qs.filter(next_check_at__lte=now)
    elif selected != "pending":
        raise Http404
    directions, trend = (
        control_charts(base, opened, today) if form.is_valid() else ([], [])
    )
    return render(
        request,
        "activity/control.html",
        {
            "form": form,
            "counts": counts,
            "direction_rows": directions,
            "trend_rows": trend,
            "scopes": [
                (label, count, query, scope == selected)
                for (label, count, query), scope in zip(
                    scopes, ("pending", "overdue", "today", "attention")
                )
            ],
            **page_context(request, request_qs.order_by("due_date", "pk")),
        },
    )
