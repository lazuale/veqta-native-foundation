"""Shared registration using the existing Django FileField."""
from hashlib import sha256

from django.db import DatabaseError, transaction

from .models import DocumentEntry, DocumentKindOfEntry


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



def register_context_originals(form, user, work=None):
    """Register originals and inherit context within the enclosing work transaction."""
    data = form.cleaned_data
    values = {"basis": data.get("basis"),
              "result_documents": list(data.get("result_documents") or ()),
              "documents": list(data.get("documents") or ())}
    uploads = [(slot, child) for slot, child in form.inline_uploads.items() if child.is_bound]
    if not uploads:
        return values
    context = {name: getattr(work, name) if work is not None else data[name]
               for name in ("direction", "period_start", "period_end", "organizations", "sites")}
    try:
        with transaction.atomic():
            for slot, child in uploads:
                for name in ("direction", "period_start", "period_end"):
                    setattr(child.instance, name, context[name])
                doc = store_original(child, user)
                for name in ("organizations", "sites"):
                    selected = context[name]
                    getattr(doc, name).set(selected.all() if work is not None else selected)
                if slot == "basis":
                    values[slot] = doc
                else:
                    values[slot].append(doc)
    except (OSError, DatabaseError):
        form.add_error(None, "Регистрация не подтверждена. Проверьте архив перед повтором и выберите файл повторно.")
        return None
    return values
