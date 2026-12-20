from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET

from activity.access import can_read_work
from documents.access import can_read_document
from workwear.access import has_read as can_read_workwear


@login_required
@require_GET
def home(request):
    """Выбирает доступный раздел, а при наличии лишь права добавления — новую форму."""
    if can_read_work(request.user):
        return redirect("activity:work_list")
    if can_read_document(request.user):
        return redirect("documents:document_list")
    if can_read_workwear(request.user):
        return redirect("workwear:registry")
    if request.user.has_perm("activity.add_work"):
        return redirect("activity:work_create")
    if request.user.has_perm("documents.add_document"):
        return redirect("documents:document_create")
    return render(request, "home.html")
