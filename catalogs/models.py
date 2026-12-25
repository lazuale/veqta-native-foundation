from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import Q


class Direction(models.Model):
    """Направление классифицирует как работы, так и документы."""

    code = models.CharField(
        "Код", max_length=64, unique=True, default=uuid4, editable=False
    )
    name = models.CharField("Направление", max_length=255)
    is_active = models.BooleanField("Активно", default=True)

    allows_direct = models.BooleanField("Без дочерней операции", default=False)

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

    last_seen_import = models.ForeignKey(
        "CatalogImport",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="Последняя выгрузка",
    )

    class Meta:
        verbose_name = "организация"
        verbose_name_plural = "Организации"

    def __str__(self):
        return self.name


class OperationKind(models.Model):
    """Вид операции участвует в названии работы; code не является её названием."""

    code = models.CharField(
        "Код", max_length=64, unique=True, default=uuid4, editable=False
    )
    name = models.CharField("Вид операции", max_length=255)
    is_active = models.BooleanField("Активен", default=True)

    direction = models.ForeignKey(
        Direction, on_delete=models.PROTECT, verbose_name="Направление"
    )

    class Meta:
        verbose_name = "вид операции"
        verbose_name_plural = "Виды операций"

    def __str__(self):
        return self.name


class DocumentKind(models.Model):
    """Вид оригинала определяет первую часть отображаемого имени."""

    code = models.CharField(
        "Код", max_length=64, unique=True, default=uuid4, editable=False
    )
    name = models.CharField("Вид документа", max_length=255)
    is_active = models.BooleanField("Активен", default=True)

    class Meta:
        verbose_name = "вид документа"
        verbose_name_plural = "Виды документов"

    def __str__(self):
        return self.name


class WorkwearItem(models.Model):
    """Каталог запрашиваемых СИЗ. Интервал не является сроком фактической выдачи."""

    code = models.CharField(
        "Код", max_length=64, unique=True, default=uuid4, editable=False
    )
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


class CatalogImport(models.Model):
    """Принятый пакет 1С; хранится результат сравнения, а не исходные CSV."""

    source_date = models.DateField("Дата выгрузки")
    accepted_at = models.DateTimeField("Время приёма", auto_now_add=True)
    accepted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="Кем принят",
    )
    employee_count = models.PositiveIntegerField("Количество сотрудников")
    manifest = models.JSONField("Файлы и итоги", default=dict, blank=True)

    class Meta:
        verbose_name = "импорт справочников"
        verbose_name_plural = "История импорта"
        ordering = ["-accepted_at", "-pk"]
        permissions = [("import_catalogs", "Может принимать справочники 1С")]
        constraints = [
            models.CheckConstraint(
                condition=Q(employee_count__gt=0), name="personnel_import_nonempty"
            ),
        ]

    def __str__(self):
        return str(self.source_date)


class ImportedCatalog(models.Model):
    """Общие реквизиты справочников, а не универсальная предметная сущность."""

    external_id = models.UUIDField("GUID 1С", null=True, blank=True, unique=True)
    name = models.CharField("Наименование", max_length=255)
    is_active = models.BooleanField("Активно", default=True)
    last_seen_import = models.ForeignKey(
        CatalogImport,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="Последняя выгрузка",
    )

    class Meta:
        abstract = True
        ordering = ["name", "pk"]

    def __str__(self):
        return self.name


class Position(ImportedCatalog):
    class Meta(ImportedCatalog.Meta):
        verbose_name = "должность"
        verbose_name_plural = "Должности"


class Department(ImportedCatalog):
    code = models.CharField("Код", max_length=64, blank=True)
    parent = models.ForeignKey(
        "self",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="Родитель",
    )

    class Meta(ImportedCatalog.Meta):
        verbose_name = "подразделение"
        verbose_name_plural = "Подразделения"


class Equipment(ImportedCatalog):
    type_name = models.CharField("Вид техники", max_length=255, blank=True)
    gov_number = models.CharField("Госномер", max_length=64, blank=True)
    inv_number = models.CharField("Инвентарный номер", max_length=64, blank=True)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="Организация",
    )
    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="Подразделение",
    )

    class Meta(ImportedCatalog.Meta):
        verbose_name = "единица техники"
        verbose_name_plural = "Техника и оборудование"
        constraints = [
            models.CheckConstraint(
                condition=Q(is_active=False)
                | Q(organization__isnull=False, department__isnull=False),
                name="equipment_active_assignment",
            ),
        ]


class Employee(models.Model):
    """Идентификатор VEQTA не изменяется при обновлении из 1С."""

    employee_guid = models.UUIDField("GUID 1С", null=True, blank=True, unique=True)
    personnel_number = models.CharField("Табельный номер", max_length=64)
    full_name = models.CharField("ФИО", max_length=255)
    organization = models.ForeignKey(
        Organization, on_delete=models.PROTECT, verbose_name="Организация"
    )
    position = models.ForeignKey(
        Position,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="Должность",
    )
    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="Подразделение",
    )
    schedule = models.CharField("График", max_length=255, blank=True)
    is_active = models.BooleanField("Активен", default=True)
    last_seen_import = models.ForeignKey(
        CatalogImport,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="Последняя выгрузка",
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

    @property
    def position_name(self):
        return self.position.name if self.position_id else ""

    @property
    def department_name(self):
        return self.department.name if self.department_id else ""

    def __str__(self):
        return f"{self.full_name} ({self.personnel_number})"


def current_employees():
    """Активные сотрудники; импортированные следуют последней выгрузке."""
    return Employee.objects.filter(is_active=True)


def current_equipment():
    return Equipment.objects.filter(is_active=True)
