from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from catalogs.classification import category_name
from catalogs.models import (
    Department,
    Direction,
    DocumentKind,
    OperationKind,
    Organization,
)
from shared.constraints import period_constraint

from .naming import document_name


def original_path(instance, filename):
    # Независимый идентификатор файла, не зависящий от изменяемых названий справочников.
    return f"originals/{uuid4().hex}"


class ContextOrigin(models.TextChoices):
    STANDALONE = "standalone", "Самостоятельный"
    INHERITED = "inherited", "Из работы"


class Document(models.Model):
    """Независимая регистрация оригинала; редакции ссылаются на предыдущую запись."""

    context_note = models.TextField("Пояснение", blank=True)
    number = models.CharField("Номер", max_length=255, blank=True)
    document_date = models.DateField("Дата документа", null=True, blank=True)
    direction = models.ForeignKey(
        Direction, on_delete=models.PROTECT, verbose_name="Направление"
    )
    operation_kind = models.ForeignKey(
        OperationKind,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        verbose_name="Вид операции",
    )
    context_origin = models.CharField(
        max_length=12,
        choices=ContextOrigin,
        default=ContextOrigin.STANDALONE,
        editable=False,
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
    departments = models.ManyToManyField(
        Department, blank=True, verbose_name="Подразделения"
    )

    class Meta:
        permissions = [("correct_archive", "Корректировать чужие архивные регистрации")]
        constraints = [
            period_constraint("document_period_pair"),
            models.CheckConstraint(
                condition=Q(context_origin__in=ContextOrigin.values),
                name="document_context_origin_choice",
            ),
            models.CheckConstraint(
                condition=~Q(supersedes=F("pk")), name="document_not_own_predecessor"
            ),
        ]

    @property
    def category_label(self):
        return category_name(self.direction, self.operation_kind, registry=True)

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
            self.departments.all(),
            self.period_start,
            self.period_end,
            self.original_name,
        )

    @property
    def record_label(self):
        return f"Документ № {self.pk}"

    @property
    def numbered_name(self):
        return f"{self.record_label} · {self.display_name}"

    def __str__(self):
        return self.numbered_name if self.pk else self.display_name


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
