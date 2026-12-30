"""Фактическая история работы и контрольные точки её изменений."""

from .models import WorkEntry, WorkKind


def record(
    work,
    user,
    kind,
    *,
    text="",
    data=None,
    related_request=None,
    documents=(),
    changes=None,
    corrects=None,
):
    """Добавляет фактическую запись и ссылки на оригиналы; вызывается в транзакции действия."""
    data = data or {}
    changes = dict(changes or {})
    if kind == WorkKind.COMPLETED:
        # Автор действия и ответственный — разные роли; в фактах P1 ответственного не выводим.
        changes["assignee_at"] = {"before": None, "after": work.assignee_id}
    item = WorkEntry.objects.create(
        work=work,
        actor=user,
        kind=kind,
        text=text,
        request=related_request,
        occurred_on=data.get("occurred_on"),
        occurred_at=data.get("occurred_at"),
        changes=changes,
        corrects=corrects,
    )
    item.documents.set(documents)


def lifecycle_anchor(work):
    """Последний факт изменения жизненного цикла или назначения; 0 для пустой истории."""
    return (
        work.entries.filter(
            kind__in=[
                WorkKind.CREATED,
                WorkKind.COMPLETED,
                WorkKind.CANCELLED,
                WorkKind.REOPENED,
                WorkKind.ASSIGNED,
            ]
        )
        .order_by("-pk")
        .values_list("pk", flat=True)
        .first()
        or 0
    )


def request_anchor(item):
    """Последний факт отправки или смены состояния запроса; 0 для пустой истории."""
    return (
        item.entries.filter(
            kind__in=[
                WorkKind.REQUESTED,
                WorkKind.FULFILLED,
                WorkKind.REQUEST_CANCELLED,
                WorkKind.REQUEST_REOPENED,
            ]
        )
        .order_by("-pk")
        .values_list("pk", flat=True)
        .first()
        or 0
    )
