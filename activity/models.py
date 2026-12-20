from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from .naming import document_name, work_name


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
        OperationKind, on_delete=models.PROTECT, verbose_name="Вид операции"
    )
    due_date = models.DateField("Срок", null=True, blank=True)
    period_start = models.DateField("Период с", null=True, blank=True)
    period_end = models.DateField("Период по", null=True, blank=True)
    next_check_at = models.DateTimeField("Следующий контроль", null=True, blank=True)
    organizations = models.ManyToManyField(
        Organization, blank=True, verbose_name="Организации"
    )
    sites = models.ManyToManyField(Site, blank=True, verbose_name="Участки")
    documents = models.ManyToManyField(
        "Document", through="WorkDocument", related_name="works"
    )

    class Meta:
        permissions = [
            ("manage_work", "Управлять работами департамента"),
            ("read_control", "Просматривать управленческий контроль"),
        ]
        constraints = [
            period_constraint("work_period_pair"),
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
    def display_name(self):
        """Название вычисляется из актуальных реквизитов и не хранится отдельно."""
        return work_name(
            self.operation_kind,
            self.direction,
            self.organizations.all(),
            self.sites.all(),
            self.period_start,
            self.period_end,
        )

    def __str__(self):
        return self.display_name


def original_path(instance, filename):
    # Независимый идентификатор файла, не зависящий от изменяемых названий справочников.
    return f"originals/{uuid4().hex}"


class Document(models.Model):
    """Независимая регистрация оригинала; редакции ссылаются на предыдущую запись."""

    context_note = models.TextField("Пояснение", blank=True)
    number = models.CharField("Номер", max_length=255, blank=True)
    document_date = models.DateField("Дата документа", null=True, blank=True)
    direction = models.ForeignKey(
        Direction, on_delete=models.PROTECT, verbose_name="Направление"
    )
    document_kind = models.ForeignKey(
        DocumentKind, on_delete=models.PROTECT, verbose_name="Вид документа"
    )
    period_start = models.DateField("Период с", null=True, blank=True)
    period_end = models.DateField("Период по", null=True, blank=True)
    file = models.FileField(
        "Файл", upload_to=original_path, max_length=255, unique=True
    )
    original_name = models.CharField(max_length=255)
    sha256 = models.CharField(max_length=64)
    size_bytes = models.PositiveBigIntegerField()
    registered_at = models.DateTimeField(auto_now_add=True)
    registrar = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    supersedes = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="revisions",
    )
    organizations = models.ManyToManyField(
        Organization, blank=True, verbose_name="Организации"
    )
    sites = models.ManyToManyField(Site, blank=True, verbose_name="Участки")

    class Meta:
        permissions = [("correct_archive", "Корректировать чужие архивные регистрации")]
        constraints = [
            period_constraint("document_period_pair"),
            models.CheckConstraint(
                condition=~Q(supersedes=F("pk")), name="document_not_own_predecessor"
            ),
        ]

    @property
    def preview_type(self):
        """Предварительный тип по имени; фактическая сигнатура проверяется при выдаче."""
        from .preview import preview_type

        return preview_type(self.original_name)

    @property
    def display_name(self):
        """Реквизиты меняют подпись, но не имя и путь сохранённого файла."""
        return document_name(
            self.document_kind,
            self.number,
            self.document_date,
            self.organizations.all(),
            self.sites.all(),
            self.period_start,
            self.period_end,
            self.original_name,
        )

    def __str__(self):
        return self.display_name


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


class DocumentKindOfEntry(models.TextChoices):
    """В архиве фиксируют регистрацию и исправление реквизитов."""

    REGISTERED = "registered", "Регистрация"
    CORRECTED = "corrected", "Исправление реквизитов"


class DocumentEntry(models.Model):
    """История регистрации или изменения реквизитов архивного документа."""

    document = models.ForeignKey(
        Document, on_delete=models.PROTECT, related_name="entries"
    )
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    recorded_at = models.DateTimeField(auto_now_add=True)
    kind = models.CharField(max_length=12, choices=DocumentKindOfEntry)
    text = models.TextField(blank=True)
    changes = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(kind__in=DocumentKindOfEntry.values),
                name="document_entry_kind_choice",
            ),
        ]
