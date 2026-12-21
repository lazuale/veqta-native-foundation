"""Явные изменения строк под блокировкой заявки и расчёт предупреждений по истории."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from catalogs.models import WorkwearItem

from .models import WorkwearLine, WorkwearRequest
from .queries import eligible


def lock_draft(request_id):
    try:
        req = WorkwearRequest.objects.select_for_update().get(pk=request_id)
    except WorkwearRequest.DoesNotExist as exc:
        raise ValidationError("Черновик уже удалён.") from exc
    if req.registered:
        raise ValidationError("Заявка зарегистрирована. Исправление доступно в Admin.")
    return req


@transaction.atomic
def add_lines(request_id, employee_ids, item_ids):
    req = lock_draft(request_id)
    employee_ids, item_ids = set(employee_ids), set(item_ids)
    if not employee_ids or not item_ids:
        raise ValidationError("Выберите сотрудников и позиции СИЗ.")
    if eligible(req).filter(pk__in=employee_ids).count() != len(employee_ids):
        raise ValidationError(
            "Изменился кадровый справочник или выбрана другая организация."
        )
    if WorkwearItem.objects.filter(pk__in=item_ids, is_active=True).count() != len(
        item_ids
    ):
        raise ValidationError("Некоторые позиции СИЗ недоступны для новых запросов.")
    existing = set(
        req.lines.filter(
            employee_id__in=employee_ids, item_id__in=item_ids
        ).values_list("employee_id", "item_id")
    )
    pairs = (
        (employee_id, item_id) for employee_id in employee_ids for item_id in item_ids
    )
    additions = [
        WorkwearLine(request=req, employee_id=e, item_id=i)
        for e, i in pairs
        if (e, i) not in existing
    ]
    WorkwearLine.objects.bulk_create(additions, batch_size=500)
    return len(additions)


@transaction.atomic
def remove_lines(
    request_id, employee_ids, item_ids, *, all_employees=False, all_items=False
):
    req = lock_draft(request_id)
    if not (all_employees or employee_ids) or not (all_items or item_ids):
        raise ValidationError("Выберите сотрудников и позиции для удаления.")
    lines = req.lines.all()
    if not all_employees:
        lines = lines.filter(employee_id__in=employee_ids)
    if not all_items:
        lines = lines.filter(item_id__in=item_ids)
    count, _ = lines.delete()
    return count


@transaction.atomic
def register(request_id, actor, request_date):
    req = lock_draft(request_id)
    if request_date > timezone.localdate():
        raise ValidationError("Дата заявки не может быть в будущем.")
    if not req.lines.exists():
        raise ValidationError("Нельзя зарегистрировать пустую заявку.")
    # Состав выбран ранее. Обновление 1С не вычёркивает уже включённых сотрудников.
    req.request_date = request_date
    req.registered_by = actor
    req.registered_at = timezone.now()
    req.save(update_fields=["request_date", "registered_by", "registered_at"])


@transaction.atomic
def delete_draft(request_id):
    lock_draft(request_id).delete()
