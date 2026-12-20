from django.db import models
from django.db.models import Q


class PersonnelImport(models.Model):
    """Только успешно принятая полная кадровая выгрузка."""

    source_date = models.DateField("Дата выгрузки")
    accepted_at = models.DateTimeField("Время приёма", auto_now_add=True)
    employee_count = models.PositiveIntegerField("Количество сотрудников")

    class Meta:
        verbose_name = "кадровая выгрузка"
        verbose_name_plural = "Кадровые выгрузки"
        ordering = ["-accepted_at", "-pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(employee_count__gt=0), name="personnel_import_nonempty"
            ),
        ]

    def __str__(self):
        return str(self.source_date)


class Employee(models.Model):
    """Различные табельные номера не объединяются, даже при совпадении GUID."""

    employee_guid = models.UUIDField("GUID 1С")
    personnel_number = models.CharField("Табельный номер", max_length=64)
    full_name = models.CharField("ФИО", max_length=255)
    organization = models.ForeignKey(
        "activity.Organization", on_delete=models.PROTECT, verbose_name="Организация"
    )
    position_name = models.CharField("Должность", max_length=255, blank=True)
    department_name = models.CharField("Подразделение", max_length=255, blank=True)
    last_seen_import = models.ForeignKey(
        PersonnelImport, on_delete=models.PROTECT, verbose_name="Последняя выгрузка"
    )

    class Meta:
        verbose_name = "сотрудник"
        verbose_name_plural = "Сотрудники"
        ordering = ["full_name", "pk"]
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "personnel_number"],
                name="personnel_org_number_unique",
            ),
            models.CheckConstraint(
                condition=~Q(personnel_number="") & ~Q(full_name=""),
                name="personnel_employee_required",
            ),
        ]

    def __str__(self):
        return f"{self.full_name} ({self.personnel_number})"


def current_employees():
    """Исчезнувшие из последней выгрузки остаются в истории, не в новом подборе."""
    latest = PersonnelImport.objects.values("pk")[:1]
    return Employee.objects.filter(last_seen_import_id__in=latest)
