from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from catalogs.models import Direction, Organization, Site
from shared.constraints import period_constraint

from .naming import document_name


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
