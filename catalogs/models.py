from django.db import models
from django.db.models import Q


class Direction(models.Model):
    """Направление классифицирует как работы, так и документы."""

    code = models.CharField("Код", max_length=64, unique=True)
    name = models.CharField("Направление", max_length=255)
    is_active = models.BooleanField("Активно", default=True)

    class Meta:
        verbose_name = "направление"
        verbose_name_plural = "Направления"

    def __str__(self):
        return self.name


class Organization(models.Model):
    """Справочник организаций, допускающий несколько значений в одном объекте."""

    name = models.CharField("Организация", max_length=255)
    is_active = models.BooleanField("Активна", default=True)

    external_id = models.CharField(
        "Идентификатор 1С", max_length=255, unique=True, null=True, blank=True
    )

    class Meta:
        verbose_name = "организация"
        verbose_name_plural = "Организации"

    def __str__(self):
        return self.name


class Site(models.Model):
    """Справочник участков, общий для работ и архива."""

    name = models.CharField("Участок", max_length=255)
    is_active = models.BooleanField("Активен", default=True)

    class Meta:
        verbose_name = "участок"
        verbose_name_plural = "Участки"

    def __str__(self):
        return self.name


class OperationKind(models.Model):
    """Вид операции участвует в названии работы; code не является её названием."""

    code = models.CharField("Код", max_length=64, unique=True)
    name = models.CharField("Вид операции", max_length=255)
    is_active = models.BooleanField("Активен", default=True)

    class Meta:
        verbose_name = "вид операции"
        verbose_name_plural = "Виды операций"

    def __str__(self):
        return self.name


class DocumentKind(models.Model):
    """Вид оригинала определяет первую часть отображаемого имени."""

    code = models.CharField("Код", max_length=64, unique=True)
    name = models.CharField("Вид документа", max_length=255)
    is_active = models.BooleanField("Активен", default=True)

    class Meta:
        verbose_name = "вид документа"
        verbose_name_plural = "Виды документов"

    def __str__(self):
        return self.name


class WorkwearItem(models.Model):
    """Каталог запрашиваемых СИЗ. Интервал не является сроком фактической выдачи."""

    code = models.CharField("Код", max_length=64, unique=True)
    name = models.CharField("Наименование", max_length=255)
    interval_days = models.PositiveIntegerField("Контрольный интервал, дней")
    is_active = models.BooleanField("Активна", default=True)

    class Meta:
        verbose_name = "позиция СИЗ"
        verbose_name_plural = "Позиции СИЗ"
        ordering = ["name", "pk"]
        constraints = [
            models.CheckConstraint(
                condition=Q(interval_days__gt=0), name="workwear_interval_positive"
            ),
        ]

    def __str__(self):
        return self.name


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
        "catalogs.Organization", on_delete=models.PROTECT, verbose_name="Организация"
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
