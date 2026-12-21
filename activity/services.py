"""Запись состояния и истории работы в транзакции вызывающей операции."""

from shared.changes import changed_values, current_values

from .history import record
from .models import Purpose, RequestStatus, WorkKind, WorkStatus
from .originals import link_originals


def assign_work(work, actor, assignee, *, text):
    before = work.assignee_id
    work.assignee = assignee
    if before == work.assignee_id:
        return
    work.save(update_fields=["assignee"])
    record(
        work,
        actor,
        WorkKind.ASSIGNED,
        text=text,
        changes={"assignee": {"before": before, "after": work.assignee_id}},
    )


def complete_work(work, actor, data, documents):
    link_originals(work, documents, Purpose.RESULT)
    work.status = WorkStatus.COMPLETED
    work.next_check_at = None
    work.save(update_fields=["status", "next_check_at"])
    record(
        work,
        actor,
        WorkKind.COMPLETED,
        text=data["text"],
        data=data,
        documents=documents,
    )


def cancel_work(work, actor, *, text):
    for item in work.requests.filter(status=RequestStatus.PENDING):
        cancel_request(work, item, actor, text=text)
    work.status = WorkStatus.CANCELLED
    work.next_check_at = None
    work.save(update_fields=["status", "next_check_at"])
    record(work, actor, WorkKind.CANCELLED, text=text)


def reopen_work(work, actor, *, text):
    work.status = WorkStatus.OPEN
    work.save(update_fields=["status"])
    record(work, actor, WorkKind.REOPENED, text=text)


def set_work_attention(work, actor, date, *, text):
    before = current_values(work, ["next_check_at"])
    work.next_check_at = date
    work.save(update_fields=["next_check_at"])
    changes = changed_values(before, current_values(work, ["next_check_at"]))
    if changes:
        record(work, actor, WorkKind.CONTROL, text=text, changes=changes)


def answer_request(work, item, actor, data, documents, *, late):
    if late:
        kind = WorkKind.LATE
    elif data["assessment"] == "fulfilled":
        kind = WorkKind.FULFILLED
        item.status = RequestStatus.FULFILLED
        item.next_check_at = None
        item.save(update_fields=["status", "next_check_at"])
    else:
        kind = WorkKind.PARTIAL
    if not late:
        link_originals(work, documents, Purpose.MATERIAL)
    record(
        work,
        actor,
        kind,
        text=data["text"],
        data=data,
        related_request=item,
        documents=documents,
    )


def cancel_request(work, item, actor, *, text):
    item.status = RequestStatus.CANCELLED
    item.next_check_at = None
    item.save(update_fields=["status", "next_check_at"])
    record(work, actor, WorkKind.REQUEST_CANCELLED, text=text, related_request=item)


def set_request_control(work, item, actor, data):
    names = ["due_date", "next_check_at"]
    before = current_values(item, names)
    for name in names:
        setattr(item, name, data[name])
    item.save(update_fields=names)
    changes = changed_values(before, current_values(item, names))
    if changes:
        record(
            work,
            actor,
            WorkKind.CONTROL,
            text=data["text"],
            related_request=item,
            changes=changes,
        )
