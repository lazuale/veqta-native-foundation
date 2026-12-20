"""Обычные формы Django, частичные ответы HTMX и узкий JSON-поиск Tom Select."""

from collections import defaultdict

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django.views.decorators.vary import vary_on_headers

from catalogs.models import Employee, PersonnelImport
from shared.access import require
from shared.http import (
    action_shell,
    form_response,
    fragment,
    hx_target,
    page_context,
    variant,
)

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
        if action_shell(request):
            return variant(
                HttpResponse(
                    headers={"HX-Redirect": reverse("workwear:detail", args=[req.pk])}
                )
            )
        return redirect("workwear:detail", pk=req.pk)
    return form_response(
        request,
        "Новая заявка на СИЗ",
        form,
        back=reverse("workwear:registry"),
        submit_label="Создать черновик",
    )


def card_context(request, req, *, remove=None, notice="", error=""):
    people = (
        Employee.objects.filter(workwearline__request=req)
        .distinct()
        .order_by("full_name", "pk")
    )
    all_pairs = list(
        req.lines.values_list("employee_id", "item_id", "item__interval_days")
    )
    as_of = req.request_date or timezone.localdate()
    previous, warnings = services.repeat_warnings(req, all_pairs, as_of)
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
        "remove": (
            remove if remove is not None else RemoveForm(req=req, auto_id="remove_%s")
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


def selection_response(request, req, form, *, error="", mode="people"):
    """Одна форма для полной страницы и общего Bootstrap Modal."""
    shell = action_shell(request)
    raw_ids = (
        form.data.get("employee_ids")
        if form.is_bound
        else form.initial.get("employee_ids")
    )
    try:
        selected = IdListField(required=False, max_length=200000).clean(raw_ids)
    except ValidationError as exc:
        selected = set()
        error = error or " ".join(exc.messages)
    selected_objects = list(services.eligible(req).filter(pk__in=selected))
    if len(selected_objects) != len(selected):
        error = error or "В выборе есть недоступные сотрудники. Проверьте подбор."
    if not form.is_bound:
        form.initial["employee_ids"] = ",".join(
            str(person.pk) for person in selected_objects
        )
    elif form.data.get("paste"):
        mode = "paste"
    elif form.data.get("group"):
        mode = "group"
    return variant(
        render(
            request,
            "workwear/selection_modal.html"
            if shell == "action-modal"
            else "workwear/selection_page.html",
            {
                "req": req,
                "selection": form,
                "selected_objects": selected_objects,
                "mode": mode,
                "shell": shell,
                "error": error,
            },
        )
    )


@login_required
@require_http_methods(["GET", "POST"])
@vary_on_headers("HX-Request", "HX-Target", "HX-History-Restore-Request")
def preview(request, pk):
    require(can_select(request.user))
    req = request_object(pk)
    partial = fragment(request)
    if req.registered:
        error = "Заявка уже зарегистрирована. Обновите карточку."
        if partial and not action_shell(request):
            return render(request, "workwear/preview_result.html", {"error": error})
        return selection_response(
            request, req, SelectionForm(req=req, auto_id="pick_%s"), error=error
        )
    if request.method == "GET":
        mode = request.GET.get("mode", "people")
        if mode not in {"people", "paste", "group"}:
            mode = "people"
        return selection_response(
            request,
            req,
            SelectionForm(
                req=req,
                auto_id="pick_%s",
                initial={"employee_ids": request.GET.get("employee_ids", "")},
            ),
            mode=mode,
        )
    form = SelectionForm(request.POST, req=req, auto_id="pick_%s")
    if form.is_valid():
        try:
            selected, ambiguous, missing, duplicate_inputs = resolve(
                req, form.cleaned_data
            )
        except ValidationError as exc:
            form.add_error(None, exc)
    if form.errors:
        if partial:
            return render(
                request,
                "workwear/preview_result.html",
                {"selection_errors": form.errors},
            )
        return selection_response(request, req, form)
    items = list(form.cleaned_data["items"])
    add = AddForm(
        initial={
            "employee_ids": ",".join(map(str, sorted(selected))),
            "items": [item.pk for item in items],
        }
    )
    known = list(services.eligible(req).filter(pk__in=selected))
    candidates = {person.pk: person for _, matches in ambiguous for person in matches}
    candidates.update({person.pk: person for person in known})
    checks = services.inspect_selection(req, candidates.values(), items)
    known_checks = [checks[person.pk] for person in known]
    return render(
        request,
        "workwear/preview_result.html" if partial else "workwear/preview.html",
        {
            "req": req,
            "partial": partial,
            "add": add,
            "known": known_checks,
            "selected_count": len(known),
            "items": items,
            "ambiguous": [
                (term, [checks[person.pk] for person in matches])
                for term, matches in ambiguous
            ],
            "missing": missing,
            "duplicate_inputs": duplicate_inputs,
            "existing_count": sum(len(check["existing"]) for check in known_checks),
            "new_count": sum(check["new_count"] for check in known_checks),
            "repeat_count": sum(len(check["repeated"]) for check in known_checks),
            "as_of": timezone.localdate(),
        },
    )


@login_required
@require_POST
def add(request, pk):
    require(can_select(request.user))
    req = request_object(pk)
    form = AddForm(request.POST)
    error = ""
    if not form.is_valid():
        error = "Некорректный выбор. Подберите сотрудников и позиции заново."
    else:
        try:
            count = services.add_lines(
                pk,
                form.cleaned_data["employee_ids"] | form.cleaned_data["resolved_ids"],
                [item.pk for item in form.cleaned_data["items"]],
            )
        except ValidationError as exc:
            error = " ".join(exc.messages)
    if error:
        return selection_response(
            request,
            request_object(pk),
            SelectionForm(req=req, auto_id="pick_%s"),
            error=error,
        )
    message = f"Добавлено строк: {count}."
    if action_shell(request):
        return variant(
            render(request, "components/action_saved.html", {"message": message})
        )
    messages.success(request, message)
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


def registration_response(request, req, form, *, error=""):
    shell = action_shell(request)
    summary_only = hx_target(request) == "workwear-registration-summary"
    if form.is_bound:
        day = form.cleaned_data["request_date"] if form.is_valid() else None
    else:
        day = form.initial.get("request_date")
    pairs = list(req.lines.values_list("employee_id", "item_id", "item__interval_days"))
    warnings = services.repeat_warnings(req, pairs, day)[1] if day else {}
    if req.registered:
        error = "Заявка уже зарегистрирована."
    if shell:
        form.fields["request_date"].widget.attrs.update(
            {
                "hx-get": reverse("workwear:register", args=[req.pk]),
                "hx-trigger": "change",
                "hx-target": "#workwear-registration-summary",
                "hx-swap": "innerHTML",
                "hx-sync": "this:replace",
                "hx-disable": "#workwear-registration-submit",
            }
        )
    context = {
        "req": req,
        "registration": form,
        "shell": shell,
        "error": error,
        "day": day,
        "employee_count": len({employee for employee, _, _ in pairs}),
        "line_count": len(pairs),
        "repeat_count": len(warnings),
    }
    template = (
        "workwear/registration_summary.html"
        if summary_only
        else (
            "workwear/registration_modal.html"
            if shell
            else "workwear/registration_page.html"
        )
    )
    return variant(render(request, template, context))


@login_required
@require_http_methods(["GET", "POST"])
def register(request, pk):
    require(request.user.has_perm("workwear.change_workwearrequest"))
    req = request_object(pk)
    if request.method == "GET":
        summary_only = hx_target(request) == "workwear-registration-summary"
        form = RegistrationForm(
            request.GET if "request_date" in request.GET or summary_only else None,
            initial={"request_date": timezone.localdate()},
        )
        return registration_response(request, req, form)
    form = RegistrationForm(request.POST)
    if not form.is_valid():
        return registration_response(request, req, form)
    try:
        services.register(pk, request.user, form.cleaned_data["request_date"])
    except ValidationError as exc:
        return registration_response(
            request, request_object(pk), form, error=" ".join(exc.messages)
        )
    message = "Факт заявки зарегистрирован."
    if action_shell(request):
        return variant(
            render(request, "components/action_saved.html", {"message": message})
        )
    messages.success(request, message)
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
@vary_on_headers("HX-Request", "HX-Target", "HX-History-Restore-Request")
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
        "workwear/history_panel.html"
        if action_shell(request) == "action-panel"
        else "workwear/history.html",
        {
            "employee": employee,
            "history_target": "#action-panel-content"
            if action_shell(request) == "action-panel"
            else "",
            "pagination_path": request.path
            if action_shell(request) == "action-panel"
            else "",
            **page_context(request, lines, 50),
        },
    )
