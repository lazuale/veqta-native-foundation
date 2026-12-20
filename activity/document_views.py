"""Private original registration, use and correction."""
from hashlib import sha256

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import DatabaseError, transaction
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods

from .access import can_manage, can_read_document, require
from .forms import AttachmentForm, CorrectEntryForm, DocumentForm
from .models import (
    Document,
    DocumentEntry,
    DocumentKindOfEntry,
    Purpose,
    Work,
    WorkDocument,
    WorkKind,
)
from .view_helpers import (
    action_shell,
    active,
    changed_values,
    current_values,
    doc_back,
    doc_for_change,
    document_queryset,
    document_saved,
    form_page,
    form_submitted,
    link_originals,
    record,
    safe_list_return,
    work_back,
    work_for_change,
    work_queryset,
    work_saved,
)


@login_required
@require_GET
def document_download(request, pk):
    require(can_read_document(request.user))
    doc = get_object_or_404(Document, pk=pk)
    try:
        stream = doc.file.open("rb")
    except OSError:
        return HttpResponse("Оригинал недоступен. Обратитесь к администратору.", status=503)
    response = FileResponse(stream, as_attachment=True, filename=doc.original_name, content_type="application/octet-stream")
    response["Cache-Control"] = "private, no-store"
    return response


def store_original(form, user, previous=None):
    """Local candidate storage only. Network durability/recovery is not admitted."""
    upload = form.cleaned_data["file"]
    digest = sha256()
    size = 0
    for chunk in upload.chunks():
        digest.update(chunk)
        size += len(chunk)
    upload.seek(0)
    doc = form.save(commit=False)
    doc.registrar = user
    doc.supersedes = previous
    doc.original_name = upload.name
    doc.sha256 = digest.hexdigest()
    doc.size_bytes = size
    # FileField delegates the actual name and bytes to Storage. No mutable metadata path.
    doc.file.save(upload.name, upload, save=False)
    copied = sha256()
    copied_size = 0
    with doc.file.open("rb") as stored:
        for chunk in iter(lambda: stored.read(1024 * 1024), b""):
            copied.update(chunk)
            copied_size += len(chunk)
    if copied_size != size or copied.hexdigest() != doc.sha256:
        raise OSError("Stored original differs from upload")
    with transaction.atomic():
        doc.save()
        form.save_m2m()
        DocumentEntry.objects.create(document=doc, actor=user, kind=DocumentKindOfEntry.REGISTERED)
    return doc


@login_required
@require_http_methods(["GET", "POST"])
def document_create(request, previous_pk=None, work_pk=None, purpose=None):
    require(request.user.has_perm("activity.add_document"))
    previous = None
    work = None
    initial = {}
    if previous_pk is not None:
        require(can_read_document(request.user))
        previous = get_object_or_404(document_queryset(), pk=previous_pk)
        initial = {"direction": previous.direction_id, "document_kind": previous.document_kind_id,
                   "organizations": [x.pk for x in previous.organizations.all()],
                   "sites": [x.pk for x in previous.sites.all()]}
    if work_pk is not None:
        require(request.user.has_perm("activity.change_work") and can_read_document(request.user))
        if purpose not in {Purpose.BASIS, Purpose.MATERIAL}:
            raise Http404
        work = get_object_or_404(work_queryset(), pk=work_pk)
        initial = {"direction": work.direction_id, "organizations": [x.pk for x in work.organizations.all()],
                   "sites": [x.pk for x in work.sites.all()], "period_start": work.period_start, "period_end": work.period_end}
    form = DocumentForm(request.POST if request.method == "POST" else None, request.FILES if request.method == "POST" else None, initial=initial)
    if request.method == "POST" and form.is_valid():
        try:
            doc = store_original(form, request.user, previous)
        except (OSError, DatabaseError):
            # An unknown/failed result is not truthfully a registered original.
            # Do not delete a possibly published file or retry blindly.
            form.add_error(None, "Регистрация не подтверждена. Проверьте архив перед повтором. При недоступности обратитесь к администратору.")
        else:
            if work is not None:
                try:
                    with transaction.atomic():
                        work = get_object_or_404(Work.objects.select_for_update(), pk=work_pk)
                        link_originals(work, [doc], purpose)
                        record(work, request.user, WorkKind.ATTACHED, documents=[doc], changes={"purpose": {"before": None, "after": purpose}})
                except (DatabaseError, Http404):
                    messages.warning(request, "Оригинал зарегистрирован, связь с работой не подтверждена. Проверьте связь перед повтором.")
                    response = redirect(doc_back(doc, request))
                    if action_shell(request):
                        return HttpResponse(headers={"HX-Redirect": response.url})
                    return response
                return work_saved(request, work)
            return document_saved(request, doc)
    back = work_back(work, request) if work else (doc_back(previous, request) if previous else reverse("activity:document_list"))
    return form_page(request, "Новая редакция" if previous else "Зарегистрировать оригинал", form, back=back, work=work, purpose=purpose, attach_mode="upload")


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def document_edit(request, pk):
    doc = doc_for_change(request, pk)
    form = DocumentForm(request.POST if request.method == "POST" else None, instance=doc)
    names = [f for f in form.fields if f != "reason"]
    before = current_values(doc, names)
    if request.method == "POST" and form.is_valid():
        saved = form.save()
        changes = changed_values(before, current_values(saved, names))
        if changes:
            DocumentEntry.objects.create(document=saved, actor=request.user, kind=DocumentKindOfEntry.CORRECTED,
                                         text=form.cleaned_data["reason"], changes=changes)
        return document_saved(request, saved)
    return form_page(request, "Исправить реквизиты", form, document=doc, back=doc_back(doc, request))


@login_required
@require_GET
def attach_choice(request, pk, purpose):
    require(request.user.has_perm("activity.change_work") and can_read_document(request.user))
    if purpose not in {Purpose.BASIS, Purpose.MATERIAL}:
        raise Http404
    work = get_object_or_404(Work, pk=pk)
    return render(request, "activity/attach_choice.html", {"work": work, "purpose": purpose, "back": safe_list_return(request, "activity:work_list")})


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def attachment_create(request, pk, purpose):
    require(can_read_document(request.user))
    work = work_for_change(request, pk)
    if purpose not in {Purpose.BASIS, Purpose.MATERIAL}:
        raise Http404
    form = AttachmentForm(request.POST if request.method == "POST" else None)
    if form_submitted(request, form):
        doc = form.cleaned_data["document"]
        if active(work):
            _, created = WorkDocument.objects.get_or_create(work=work, document=doc, purpose=purpose)
        else:
            created = True
        if created:
            record(work, request.user, WorkKind.ATTACHED, documents=[doc], changes={"purpose": {"before": None, "after": purpose}})
        return work_saved(request, work)
    return form_page(request, "Выбрать оригинал", form, work=work, back=work_back(work, request), purpose=purpose, attach_mode="existing")


@login_required
@require_http_methods(["GET", "POST"])
@transaction.atomic
def attachment_correct(request, pk, link_pk):
    require(can_read_document(request.user))
    work = work_for_change(request, pk)
    require(can_manage(request.user, work))
    link = get_object_or_404(work.attachments.select_related("document"), pk=link_pk)
    form = CorrectEntryForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        record(work, request.user, WorkKind.CORRECTION, text=form.cleaned_data["text"], documents=[link.document],
               changes={"purpose": {"before": link.purpose, "after": None}})
        link.delete()  # Only current relationship; historical references and original remain.
        return work_saved(request, work)
    return form_page(request, "Исправить ошибочную текущую связь", form, work=work, back=work_back(work, request))
