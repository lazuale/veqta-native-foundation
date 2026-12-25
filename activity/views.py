"""Представления чтения: реестры работ и документов, карточки и контроль."""

from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import (
    Case,
    F,
    IntegerField,
    Q,
    Value,
    When,
)
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.functional import cached_property
from django.views.decorators.http import require_GET
from django.views.decorators.vary import vary_on_headers

from documents.access import can_correct_document, can_read_document
from documents.queries import document_queryset
from shared.access import require
from shared.http import fragment, hx_target, page_context, safe_list_return
from shared.presentation import work_count_label

from .access import can_manage, can_read_work
from .card_pages import (
    attachment_page,
    fact_document_pages,
    fact_documents,
    section_page,
)
from .forms import ControlFilter, WorkFilter
from .history import lifecycle_anchor
from .models import (
    Priority,
    RequestStatus,
    WorkKind,
    WorkStatus,
)
from .queries import control_data, related_works, work_filters, work_queryset
from .view_helpers import change_lines


class WorkPaginator(Paginator):
    """Считает уникальные работы без вычисления отображаемых аннотаций."""

    @cached_property
    def count(self):
        return self.object_list.order_by().values("pk").distinct().count()


def prepare_card_detail(card, request, back):
    from django.db.models import prefetch_related_objects

    prefetch_related_objects([card], "subjects")
    pages = {}
    for name in ("employee", "equipment"):
        if request.user.has_perm("catalogs.view_" + name):
            rows = (
                getattr(card, name + "_links")
                .order_by(name + "_id")
                .select_related(name, "organization_at", "department_at")
                .prefetch_related("subject_links__subject")
            )
            pages[name + "_page"] = section_page(request, rows, name + "_page", back)
    return pages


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
    form = WorkFilter(data, user=request.user)
    today = timezone.localdate()
    now = timezone.now()
    qs = work_queryset()
    paginator_class = Paginator
    if form.is_valid():
        if form.cleaned_data["q"]:
            paginator_class = WorkPaginator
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
    paging = page_context(request, qs, paginator_class=paginator_class)
    count = paging["page"].paginator.count
    context = {
        "form": form,
        "work_count": work_count_label(count),
        "today": today,
        "now": now,
        "return_url": request.get_full_path(),
        **paging,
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
    result = (
        entries.filter(kind=WorkKind.COMPLETED).first()
        if work.status == WorkStatus.COMPLETED
        else None
    )
    back = safe_list_return(request, "activity:work_list")
    history = section_page(request, entries, "page", back)
    change_lines(history, show_docs=show_docs, user=request.user)
    if show_docs:
        fact_document_pages(request, history, back)
    attachments = attachment_page(request, work, back) if show_docs else None
    context = {
        "work": work,
        **prepare_card_detail(work, request, back),
        "card_partial": hx_target(request) == "work-card",
        "result": result,
        "show_docs": show_docs,
        "attachments": attachments.object_list if attachments else [],
        "attachment_paging": attachments,
        "result_documents": section_page(
            request,
            fact_documents().filter(work_entries=result),
            "result_docs_page",
            back,
        )
        if result and show_docs
        else (),
        "result_corrections": section_page(
            request,
            result.corrections.select_related("actor").order_by("pk"),
            "corrections_page",
            back,
        )
        if result
        else (),
        "pending": section_page(
            request,
            work.requests.filter(status=RequestStatus.PENDING).order_by(
                "due_date", "pk"
            ),
            "pending_page",
            back,
        ),
        "closed_requests": section_page(
            request,
            work.requests.exclude(status=RequestStatus.PENDING).order_by("-pk"),
            "closed_page",
            back,
        ),
        "manage": can_manage(request.user, work),
        "anchor": lifecycle_anchor(work),
        "back": back,
        "today": timezone.localdate(),
        "now": timezone.now(),
        "page": history,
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
@vary_on_headers("HX-Request", "HX-Target", "HX-History-Restore-Request")
def document_detail(request, pk):
    """Независимые страницы редакций, обратных связей и истории."""
    require(can_read_document(request.user))
    doc = get_object_or_404(document_queryset(), pk=pk)
    back = safe_list_return(request, "documents:document_list")
    works = (
        section_page(request, related_works(doc), "works_page", back)
        if can_read_work(request.user)
        else ()
    )
    history = section_page(request, doc.entries.select_related("actor"), "page", back)
    change_lines(history, user=request.user)
    return render(
        request,
        "activity/document_card.html"
        if hx_target(request) == "document-card"
        else "activity/document_detail.html",
        {
            "document": doc,
            **prepare_card_detail(doc, request, back),
            "can_correct": can_correct_document(request.user, doc),
            "back": back,
            "works": works,
            "revisions": section_page(
                request,
                document_queryset().filter(supersedes=doc).order_by("pk"),
                "revisions_page",
                back,
            ),
            "page": history,
        },
    )


@login_required
@require_GET
def control(request):
    """Независимые счётчики работ и запросов с детализацией тех же фильтров."""
    require(
        can_read_work(request.user) and request.user.has_perm("activity.read_control")
    )
    now = timezone.now()
    form = ControlFilter(request.GET)
    scope_names = ("pending", "overdue", "today", "attention")
    selected = request.GET.get("requests", "pending")
    if selected not in scope_names:
        raise Http404
    data = control_data(form.cleaned_data if form.is_valid() else None, now, selected)
    params = data.pop("params")
    work_counts = data.pop("work_counts")
    request_counts = data.pop("request_counts")
    request_qs = data.pop("requests")

    def work_link(**kwargs):
        return "?" + urlencode({"scope": "all", **params, **kwargs})

    def request_link(scope):
        return "?" + urlencode({**params, "requests": scope})

    counts = [
        ("Открытые работы", work_counts["opened"], work_link(status="open")),
        ("Просрочено", work_counts["overdue"], work_link(focus="overdue")),
        ("Ожидают ответа", work_counts["waiting"], work_link(focus="waiting")),
        ("Не назначено", work_counts["unassigned"], work_link(focus="unassigned")),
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
    return render(
        request,
        "activity/control.html",
        {
            "form": form,
            "counts": counts,
            "request_total": request_counts["total"],
            "request_scope": selected,
            **data,
            "overdue_url": work_link(focus="overdue"),
            "scopes": [
                (label, count, query, scope == selected)
                for (label, count, query), scope in zip(scopes, scope_names)
            ],
            **page_context(request, request_qs),
        },
    )
