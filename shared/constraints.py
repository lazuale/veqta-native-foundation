from django.db import models
from django.db.models import F, Q


def period_constraint(name):
    """Обе границы периода отсутствуют либо обе заданы в правильном порядке."""
    return models.CheckConstraint(
        name=name,
        condition=Q(period_start__isnull=True, period_end__isnull=True)
        | Q(
            period_start__isnull=False,
            period_end__isnull=False,
            period_start__lte=F("period_end"),
        ),
    )
