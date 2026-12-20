def can_read_document(user):
    """Право изменения документа тоже даёт доступ к чтению."""
    return user.has_perm("documents.view_document") or user.has_perm(
        "documents.change_document"
    )


def can_correct_document(user, document):
    """Регистратор либо уполномоченный корректировщик с правом изменения."""
    return user.has_perm("documents.change_document") and (
        document.registrar_id == user.pk or user.has_perm("documents.correct_archive")
    )
