from django.conf import settings
from django.db import models
from django.db.models import Q

from catalogs.models import WorkwearItem


class WorkwearRequest(models.Model):
    """Факт запроса, а не факт выдачи. Черновик определяется отсутствием регистрации."""

    organization = models.ForeignKey(
        "catalogs.Organization", on_delete=models.PROTECT, verbose_name="Организация"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="created_workwear_requests",
        verbose_name="Автор",
    )
    created_at = models.DateTimeField("Создана", auto_now_add=True)
    request_date = models.DateField("Дата заявки", null=True, blank=True)
    registered_at = models.DateTimeField("Время регистрации", null=True, blank=True)
    registered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="registered_workwear_requests",
        verbose_name="Регистратор",
    )

    class Meta:
        verbose_name = "заявка на СИЗ"
        verbose_name_plural = "Заявки на СИЗ"
        ordering = ["-created_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(
                        registered_at__isnull=True,
                        registered_by__isnull=True,
                        request_date__isnull=True,
                    )
                    | Q(
                        registered_at__isnull=False,
                        registered_by__isnull=False,
                        request_date__isnull=False,
                    )
                ),
                name="workwear_registration_complete",
            ),
        ]

    @property
    def registered(self):
        return self.registered_at is not None

    def __str__(self):
        return f"Заявка № {self.pk}"


class WorkwearLine(models.Model):
    """Один факт запроса одной позиции для сотрудника; без промежуточного состава."""

    request = models.ForeignKey(
        WorkwearRequest,
        on_delete=models.CASCADE,
        related_name="lines",
        verbose_name="Заявка",
    )
    employee = models.ForeignKey(
        "catalogs.Employee", on_delete=models.PROTECT, verbose_name="Сотрудник"
    )
    item = models.ForeignKey(
        WorkwearItem, on_delete=models.PROTECT, verbose_name="Позиция СИЗ"
    )

    class Meta:
        verbose_name = "строка заявки"
        verbose_name_plural = "Строки заявок"
        constraints = [
            models.UniqueConstraint(
                fields=["request", "employee", "item"], name="workwear_unique_line"
            ),
        ]

    def __str__(self):
        return f"{self.employee} — {self.item}"
