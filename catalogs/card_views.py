"""Bounded, permission-checked search for card objects."""

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404, JsonResponse
from django.views.decorators.http import require_GET

from .models import Employee, Equipment
from .search import search_employees, search_equipment


@login_required
@require_GET
def address_options(request, collection):
    if not any(
        request.user.has_perm(name)
        for name in (
            "activity.view_work",
            "activity.change_work",
            "activity.add_work",
            "documents.view_document",
            "documents.add_document",
            "documents.change_document",
        )
    ):
        raise PermissionDenied
    if collection == "employees":
        model = Employee
        fields = ("full_name", "personnel_number")
        search = search_employees
    elif collection == "equipment":
        model = Equipment
        fields = ("name", "gov_number", "inv_number")
        search = search_equipment
    else:
        raise Http404
    if not request.user.has_perm("catalogs.view_" + model._meta.model_name):
        raise PermissionDenied
    term = request.GET.get("q", "").strip()[:200]
    if len(term) < 2:
        return JsonResponse({"results": []})
    historical = request.GET.get("history") == "1"
    if historical and not any(
        request.user.has_perm(name)
        for name in (
            "activity.view_work",
            "activity.change_work",
            "documents.view_document",
            "documents.change_document",
        )
    ):
        raise PermissionDenied
    queryset = model.objects.all()
    if not historical:
        queryset = queryset.filter(is_active=True)
    related = ("organization", "department")
    if collection == "employees":
        related += ("position",)
    rows = search(queryset, term).select_related(*related)[:40]
    return JsonResponse(
        {
            "results": [
                {
                    "id": row.pk,
                    "label": " · ".join(
                        str(getattr(row, field))
                        for field in fields
                        if getattr(row, field)
                    )
                    + (f" · {row.organization.name}" if row.organization else ""),
                    "detail": " · ".join(
                        value
                        for value in (
                            "Неактивен" if not row.is_active else "",
                            row.department.name if row.department_id else "",
                            row.position_name
                            if collection == "employees"
                            else row.type_name,
                        )
                        if value
                    ),
                }
                for row in rows
            ]
        }
    )
