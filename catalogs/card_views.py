"""Bounded, permission-checked search for card objects."""

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import Http404, JsonResponse
from django.views.decorators.http import require_GET

from .models import Employee, Equipment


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
    elif collection == "equipment":
        model = Equipment
        fields = ("name", "gov_number", "inv_number")
    else:
        raise Http404
    if not request.user.has_perm("catalogs.view_" + model._meta.model_name):
        raise PermissionDenied
    term = request.GET.get("q", "").strip()[:200]
    if len(term) < 2:
        return JsonResponse({"results": []})
    query = Q()
    for field in fields:
        query |= Q(**{field + "__icontains": term})
    rows = (
        model.objects.filter(is_active=True)
        .filter(query)
        .select_related("organization")
        .order_by(fields[0], "pk")[:40]
    )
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
                }
                for row in rows
            ]
        }
    )
