"""Обычные формы Django, частичные ответы HTMX и узкий JSON-поиск Tom Select."""

from collections import defaultdict

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django.views.decorators.vary import vary_on_headers

from catalogs.models import Employee, PersonnelImport
from shared.access import require
from shared.http import fragment, page_context

from . import services
from .access import can_read_workwear, can_select
from .forms import (
    AddForm,
    IdListField,
    RegistrationForm,
    RegistryFilter,
    RemoveForm,
    RequestForm,
    SelectionForm,
)
from .models import WorkwearLine, WorkwearRequest
from .selection import resolve, search


def request_object(pk):
    return get_object_or_404(
        WorkwearRequest.objects.select_related(
            "organization", "created_by", "registered_by"
        ),
        pk=pk,
    )


@login_required
@require_GET
@vary_on_headers("HX-Request", "HX-History-Restore-Request")
def registry(request):
    require(can_read_workwear(request.user))
    form = RegistryFilter(request.GET)
    requests = WorkwearRequest.objects.select_related("organization", "created_by")
    if form.is_valid():
        data = form.cleaned_data
        if data["organization"]:
            requests = requests.filter(organization=data["organization"])
        if data["status"]:
            requests = requests.filter(registered_at__isnull=data["status"] == "draft")
        if data["q"]:
            q = data["q"]
            matching_lines = WorkwearLine.objects.filter(
                Q(employee__full_name__icontains=q)
                | Q(employee__personnel_number__icontains=q)
            ).values("request_id")
            condition = Q(pk__in=matching_lines)
            if q.isdecimal() and len(q) < 19:
                condition |= Q(pk=int(q))
            requests = requests.filter(condition)
    else:
        requests = requests.none()
    requests = requests.annotate(
        employee_count=Count("lines__employee", distinct=True),
        line_count=Count("lines"),
    ).order_by("-created_at", "-pk")
    return render(
        request,
        "workwear/registry_results.html"
        if fragment(request)
        else "workwear/registry.html",
        {"form": form, **page_context(request, requests, 50)},
    )


@login_required
@require_http_methods(["GET", "POST"])
def create(request):
    require(can_read_workwear(request.user))
    require(request.user.has_perm("workwear.add_workwearrequest"))
    form = RequestForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        req = form.save(commit=False)
        req.created_by = request.user
        req.save()
        return redirect("workwear:detail", pk=req.pk)
    return render(
        request,
        "components/form.html",
        {
            "title": "Новая заявка на СИЗ",
            "form": form,
            "back": reverse("workwear:registry"),
            "submit_label": "Создать черновик",
        },
    )


def card_context(
    request, req, *, selection=None, remove=None, registration=None, notice="", error=""
):
    people = (
        Employee.objects.filter(workwearline__request=req)
        .distinct()
        .order_by("full_name", "pk")
    )
    all_pairs = list(
        req.lines.values_list("employee_id", "item_id", "item__interval_days")
    )
    as_of = req.request_date or timezone.localdate()
    previous = services.repeat_dates(
        req, {e for e, _, _ in all_pairs}, {i for _, i, _ in all_pairs}
    )
    warnings = {
        (e, i): interval - (as_of - previous[(e, i)]).days
        for e, i, interval in all_pairs
        if (e, i) in previous and (as_of - previous[(e, i)]).days < interval
    }
    repeat_only = request.GET.get("repeat") == "1"
    if repeat_only:
        people = people.filter(pk__in={e for e, _ in warnings})
    pagination = page_context(request, people, 50)
    members = list(pagination["page"].object_list)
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
    edit = not req.registered and request.user.has_perm(
        "workwear.change_workwearrequest"
    )
    select = edit and can_select(request.user)
    selection = (
        (
            selection
            if selection is not None
            else SelectionForm(req=req, auto_id="pick_%s")
        )
        if select
        else None
    )
    selected_objects = []
    if selection is not None and selection.is_bound:
        try:
            selected = IdListField(required=False, max_length=200000).clean(
                selection.data.get("employee_ids")
            )
        except ValidationError:
            selected = set()
        selected_objects = services.eligible(req).filter(pk__in=selected)
    return {
        "req": req,
        "rows": [(employee, grouped[employee.pk]) for employee in members],
        **pagination,
        "line_count": len(all_pairs),
        "repeat_count": len(warnings),
        "repeat_only": repeat_only,
        "employee_count": len({e for e, _, _ in all_pairs}),
        "edit": edit,
        "select": select,
        "selection": selection,
        "selected_objects": selected_objects,
        "remove": (
            remove if remove is not None else RemoveForm(req=req, auto_id="remove_%s")
        )
        if edit
        else None,
        "registration": (
            registration
            if registration is not None
            else RegistrationForm(initial={"request_date": timezone.localdate()})
        )
        if edit
        else None,
        "latest": PersonnelImport.objects.first(),
        "notice": notice,
        "error": error,
        "as_of": req.request_date or timezone.localdate(),
        "can_delete": not req.registered
        and request.user.has_perm("workwear.delete_workwearrequest"),
    }


@vary_on_headers("HX-Request", "HX-History-Restore-Request")
def render_card(request, req, **kwargs):
    template = "workwear/card.html" if fragment(request) else "workwear/detail.html"
    return render(request, template, card_context(request, req, **kwargs))


@login_required
@require_GET
def detail(request, pk):
    require(can_read_workwear(request.user))
    return render_card(request, request_object(pk))


@login_required
@require_GET
def employee_options(request, pk):
    require(can_select(request.user))
    req = request_object(pk)
    query = request.GET.get("q", "").strip()
    if req.registered or not 2 <= len(query) <= 200:
        return JsonResponse({"results": []})
    return JsonResponse(
        {
            "results": [
                {
                    "value": str(person.pk),
                    "text": f"{person.full_name} · {person.personnel_number} · {person.position_name}",
                    "department": person.department_name,
                }
                for person in search(req, query)
            ]
        }
    )


@login_required
@require_POST
def preview(request, pk):
    require(can_select(request.user))
    req = request_object(pk)
    if req.registered:
        return render_card(request, req, error="Заявка уже зарегистрирована.")
    form = SelectionForm(request.POST, req=req, auto_id="pick_%s")
    if not form.is_valid():
        return render_card(request, req, selection=form)
    try:
        selected, ambiguous, missing = resolve(req, form.cleaned_data)
    except ValidationError as exc:
        form.add_error(None, exc)
        return render_card(request, req, selection=form)
    items = list(form.cleaned_data["items"])
    add = AddForm(
        initial={
            "employee_ids": ",".join(map(str, sorted(selected))),
            "items": [item.pk for item in items],
        }
    )
    known = services.eligible(req).filter(pk__in=selected)
    return render(
        request,
        "workwear/preview.html",
        {
            "req": req,
            "add": add,
            "known": known,
            "selected_count": len(selected),
            "items": items,
            "ambiguous": ambiguous,
            "missing": missing,
        },
    )


@login_required
@require_POST
def add(request, pk):
    require(can_select(request.user))
    req = request_object(pk)
    form = AddForm(request.POST)
    if not form.is_valid():
        return render_card(
            request,
            req,
            error="Некорректный выбор. Подберите сотрудников и позиции заново.",
        )
    try:
        count = services.add_lines(
            pk,
            form.cleaned_data["employee_ids"] | form.cleaned_data["resolved_ids"],
            [item.pk for item in form.cleaned_data["items"]],
        )
    except ValidationError as exc:
        return render_card(request, request_object(pk), error=" ".join(exc.messages))
    messages.success(request, f"Добавлено строк: {count}.")
    return redirect("workwear:detail", pk=pk)


@login_required
@require_POST
def remove(request, pk):
    require(request.user.has_perm("workwear.change_workwearrequest"))
    req = request_object(pk)
    form = RemoveForm(request.POST, req=req, auto_id="remove_%s")
    if not form.is_valid():
        return render_card(
            request, req, remove=form, error="Проверьте выбранные позиции."
        )
    data = form.cleaned_data
    try:
        count = services.remove_lines(
            pk,
            data["employee_ids"],
            [item.pk for item in data["items"]],
            all_employees=data["all_employees"],
            all_items=data["all_items"],
        )
    except ValidationError as exc:
        return render_card(request, request_object(pk), error=" ".join(exc.messages))
    if fragment(request):
        return render_card(
            request, request_object(pk), notice=f"Удалено строк: {count}."
        )
    messages.success(request, f"Удалено строк: {count}.")
    return redirect("workwear:detail", pk=pk)


@login_required
@require_POST
def register(request, pk):
    require(request.user.has_perm("workwear.change_workwearrequest"))
    req = request_object(pk)
    form = RegistrationForm(request.POST)
    if not form.is_valid():
        return render_card(request, req, registration=form)
    try:
        services.register(pk, request.user, form.cleaned_data["request_date"])
    except ValidationError as exc:
        return render_card(request, request_object(pk), error=" ".join(exc.messages))
    messages.success(request, "Факт заявки зарегистрирован.")
    return redirect("workwear:detail", pk=pk)


@login_required
@require_POST
def delete(request, pk):
    require(can_read_workwear(request.user))
    require(request.user.has_perm("workwear.delete_workwearrequest"))
    request_object(pk)
    try:
        services.delete_draft(pk)
    except ValidationError as exc:
        return render_card(request, request_object(pk), error=" ".join(exc.messages))
    messages.success(request, "Черновик удалён.")
    return redirect("workwear:registry")


@login_required
@require_GET
def employee_history(request, pk):
    require(can_read_workwear(request.user))
    require(request.user.has_perm("catalogs.view_employee"))
    employee = get_object_or_404(Employee.objects.select_related("organization"), pk=pk)
    lines = (
        WorkwearLine.objects.filter(
            employee=employee, request__registered_at__isnull=False
        )
        .select_related("request__organization", "item")
        .order_by("-request__request_date", "-request_id", "item__name")
    )
    return render(
        request,
        "workwear/history.html",
        {
            "employee": employee,
            **page_context(request, lines, 50),
        },
    )
