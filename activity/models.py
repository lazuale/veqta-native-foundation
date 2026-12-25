from django.conf import settings
from django.db import models
from django.db.models import Q

from catalogs.card_criteria import Action, Discrepancy, System
from catalogs.card_fields import (
    CardAddress,
    CardPeriod,
    CardSubject,
    address_constraints,
    choice_constraint,
    discrepancy_constraint,
    discrepancy_field,
    mapping_constraints,
    subject_constraints,
)
from catalogs.models import Department, Direction, OperationKind, Organization
from documents.models import Document
from shared.constraints import period_constraint

from .naming import work_name


class WorkStatus(models.TextChoices):
    """Ожидание ответа вычисляется по запросам, отдельного статуса работы нет."""

    OPEN = "open", "Открыта"
    COMPLETED = "completed", "Завершена"
    CANCELLED = "cancelled", "Отменена"


class Priority(models.TextChoices):
    """Приоритет работы, независимый от её состояния и срока."""

    NORMAL = "normal", "Обычный"
    HIGH = "high", "Высокий"
    CRITICAL = "critical", "Критический"


class RequestStatus(models.TextChoices):
    """Состояние ответа на уже отправленный внешний запрос."""

    PENDING = "pending", "Ожидает ответа"
    FULFILLED = "fulfilled", "Ответ получен"
    CANCELLED = "cancelled", "Отменён"


class Purpose(models.TextChoices):
    """Назначение оригинала именно в данной работе, а не свойство файла."""

    BASIS = "basis", "Основание"
    MATERIAL = "material", "Материал"
    RESULT = "result", "Результат"


class WorkKind(models.TextChoices):
    """Виды событий хронологии; не все события меняют состояние."""

    CREATED = "created", "Регистрация"
    EDITED = "edited", "Изменение сведений"
    ASSIGNED = "assigned", "Назначение"
    NOTE = "note", "Действие"
    COMPLETED = "completed", "Завершение"
    CANCELLED = "cancelled", "Отмена"
    REOPENED = "reopened", "Возобновление"
    REQUESTED = "requested", "Запрос отправлен"
    CONTACT = "contact", "Обращение"
    PARTIAL = "partial", "Частичный ответ"
    FULFILLED = "fulfilled", "Достаточный ответ"
    LATE = "late", "Дополнение к закрытому запросу"
    REQUEST_CANCELLED = "request_cancelled", "Запрос отменён"
    REQUEST_REOPENED = "request_reopened", "Исправлена достаточность ответа"
    CONTROL = "control", "Изменение контроля"
    ATTACHED = "attached", "Документ прикреплён"
    CORRECTION = "correction", "Исправление"


def occurrence_constraint(first, second, name):
    """Дата и точный момент не задаются одновременно; оба могут быть пустыми."""
    return models.CheckConstraint(
        name=name,
        condition=Q(**{f"{first}__isnull": True}) | Q(**{f"{second}__isnull": True}),
    )


class Work(models.Model):
    """Текущая карточка работы; факты и исправления хранятся отдельно в WorkEntry."""

    description = models.TextField("Пояснение", blank=True)
    status = models.CharField(
        "Состояние", max_length=12, choices=WorkStatus, default=WorkStatus.OPEN
    )
    priority = models.CharField(
        "Приоритет", max_length=8, choices=Priority, default=Priority.NORMAL
    )
    created_at = models.DateTimeField(auto_now_add=True)
    creator = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_works"
    )
    assignee = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="assigned_works",
        null=True,
        blank=True,
        verbose_name="Ответственный",
    )
    direction = models.ForeignKey(
        Direction, on_delete=models.PROTECT, verbose_name="Направление"
    )
    operation_kind = models.ForeignKey(
        OperationKind,
        on_delete=models.PROTECT,
        verbose_name="Вид операции",
        null=True,
        blank=True,
    )
    due_date = models.DateField("Срок", null=True, blank=True)
    period_start = models.DateField("Период с", null=True, blank=True)
    period_end = models.DateField("Период по", null=True, blank=True)
    next_check_at = models.DateTimeField("Следующий контроль", null=True, blank=True)
    organizations = models.ManyToManyField(
        Organization, blank=True, verbose_name="Организации"
    )
    departments = models.ManyToManyField(
        Department, blank=True, verbose_name="Подразделения"
    )
    documents = models.ManyToManyField(
        "documents.Document", through="WorkDocument", related_name="works"
    )

    systems = models.CharField(
        "Система", max_length=12, choices=System, null=True, blank=True
    )
    discrepancies = discrepancy_field()
    action = models.CharField(
        "Действие", max_length=32, choices=Action, null=True, blank=True
    )
    personnel_effective_on = models.DateField(
        "Дата кадрового действия", null=True, blank=True
    )
    employees = models.ManyToManyField(
        "catalogs.Employee", through="WorkEmployee", related_name="works", blank=True
    )
    equipments = models.ManyToManyField(
        "catalogs.Equipment", through="WorkEquipment", related_name="works", blank=True
    )

    class Meta:
        permissions = [
            ("manage_work", "Управлять работами департамента"),
            ("read_control", "Просматривать управленческий контроль"),
        ]
        constraints = [
            period_constraint("work_period_pair"),
            choice_constraint(
                "systems", System.values, "work_systems_choice", nullable=True
            ),
            discrepancy_constraint("work_discrepancies_choice"),
            choice_constraint(
                "action", Action.values, "work_action_choice", nullable=True
            ),
            models.CheckConstraint(
                condition=Q(status__in=WorkStatus.values), name="work_status_choice"
            ),
            models.CheckConstraint(
                condition=Q(priority__in=Priority.values), name="work_priority_choice"
            ),
            models.CheckConstraint(
                condition=Q(status=WorkStatus.OPEN) | Q(next_check_at__isnull=True),
                name="work_closed_no_attention",
            ),
        ]

    @property
    def is_open(self):
        return self.status == WorkStatus.OPEN

    @property
    def display_name(self):
        """Название вычисляется из актуальных реквизитов и не хранится отдельно."""
        return work_name(
            self.operation_kind,
            self.direction,
            self.organizations.all(),
            self.departments.all(),
            self.period_start,
            self.period_end,
        )

    @property
    def registry_name(self):
        """Компактная строка реестра: период отображается отдельной строкой."""
        return work_name(
            self.operation_kind,
            self.direction,
            self.organizations.all(),
            self.departments.all(),
            self.period_start,
            self.period_end,
            registry=True,
        )

    @property
    def discrepancy_labels(self):
        return [Discrepancy(code).label for code in self.discrepancies]

    @property
    def record_label(self):
        return f"Работа № {self.pk}"

    @property
    def numbered_name(self):
        return f"{self.record_label} · {self.display_name}"

    def __str__(self):
        return self.numbered_name if self.pk else self.display_name


class Request(models.Model):
    """Факт отправленного запроса, состояние ответа и плановый контроль."""

    work = models.ForeignKey(Work, on_delete=models.PROTECT, related_name="requests")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    created_at = models.DateTimeField(auto_now_add=True)
    recipient = models.CharField("Кому", max_length=255)
    subject = models.TextField("Предмет")
    sent_on = models.DateField("Дата отправки", null=True, blank=True)
    sent_at = models.DateTimeField("Момент отправки", null=True, blank=True)
    due_date = models.DateField("Срок ответа")
    status = models.CharField(
        max_length=12, choices=RequestStatus, default=RequestStatus.PENDING
    )
    next_check_at = models.DateTimeField("Следующий контроль", null=True, blank=True)

    class Meta:
        constraints = [
            occurrence_constraint("sent_on", "sent_at", "request_occurrence_choice"),
            models.CheckConstraint(
                condition=Q(status__in=RequestStatus.values),
                name="request_status_choice",
            ),
            models.CheckConstraint(
                condition=Q(status=RequestStatus.PENDING)
                | Q(next_check_at__isnull=True),
                name="request_closed_no_attention",
            ),
        ]


class WorkDocument(models.Model):
    """Текущая связь работы с оригиналом и назначением; не заменяет историю."""

    work = models.ForeignKey(Work, on_delete=models.PROTECT, related_name="attachments")
    document = models.ForeignKey(
        Document, on_delete=models.PROTECT, related_name="attachments"
    )
    purpose = models.CharField("Назначение", max_length=8, choices=Purpose)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["work", "document", "purpose"],
                name="work_document_purpose_unique",
            ),
            models.CheckConstraint(
                condition=Q(purpose__in=Purpose.values),
                name="work_document_purpose_choice",
            ),
        ]


class WorkEntry(models.Model):
    """Предметный факт работы; уточнение ссылается на прежнюю запись."""

    work = models.ForeignKey(Work, on_delete=models.PROTECT, related_name="entries")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    kind = models.CharField(max_length=24, choices=WorkKind)
    recorded_at = models.DateTimeField(auto_now_add=True)
    occurred_on = models.DateField(null=True, blank=True)
    occurred_at = models.DateTimeField(null=True, blank=True)
    text = models.TextField(blank=True)
    changes = models.JSONField(default=dict, blank=True)
    request = models.ForeignKey(
        Request, null=True, blank=True, on_delete=models.PROTECT, related_name="entries"
    )
    corrects = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="corrections",
    )
    documents = models.ManyToManyField(
        Document, blank=True, related_name="work_entries"
    )

    class Meta:
        ordering = ["-id"]
        constraints = [
            occurrence_constraint(
                "occurred_on", "occurred_at", "work_entry_occurrence_choice"
            ),
            models.CheckConstraint(
                condition=Q(kind__in=WorkKind.values), name="work_entry_kind_choice"
            ),
        ]


class WorkSubject(CardSubject):
    work = models.ForeignKey(Work, on_delete=models.PROTECT, related_name="subjects")

    class Meta:
        constraints = subject_constraints("work_subject", "work")
        indexes = [models.Index(fields=["code", "work"], name="work_subject_lookup")]


class WorkEmployee(CardAddress):
    work = models.ForeignKey(
        Work, on_delete=models.PROTECT, related_name="employee_links"
    )
    employee = models.ForeignKey(
        "catalogs.Employee", on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = address_constraints("work_employee", "work", "employee")
        indexes = [
            models.Index(fields=["employee", "work"], name="work_employee_lookup")
        ]


class WorkEmployeeSubject(CardPeriod):
    link = models.ForeignKey(
        WorkEmployee, on_delete=models.CASCADE, related_name="subject_links"
    )
    subject = models.ForeignKey(
        WorkSubject, on_delete=models.CASCADE, related_name="employee_links"
    )

    class Meta:
        constraints = mapping_constraints("work_employee_subject")
        indexes = [
            models.Index(
                fields=["subject", "link"], name="work_employee_subject_lookup"
            )
        ]


class WorkEquipment(CardAddress):
    work = models.ForeignKey(
        Work, on_delete=models.PROTECT, related_name="equipment_links"
    )
    equipment = models.ForeignKey(
        "catalogs.Equipment", on_delete=models.PROTECT, related_name="+"
    )

    class Meta:
        constraints = address_constraints("work_equipment", "work", "equipment")
        indexes = [
            models.Index(fields=["equipment", "work"], name="work_equipment_lookup")
        ]


class WorkEquipmentSubject(CardPeriod):
    link = models.ForeignKey(
        WorkEquipment, on_delete=models.CASCADE, related_name="subject_links"
    )
    subject = models.ForeignKey(
        WorkSubject, on_delete=models.CASCADE, related_name="equipment_links"
    )

    class Meta:
        constraints = mapping_constraints("work_equipment_subject")
        indexes = [
            models.Index(
                fields=["subject", "link"], name="work_equipment_subject_lookup"
            )
        ]
