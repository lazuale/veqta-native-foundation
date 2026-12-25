from uuid import uuid4

from django.conf import settings
from django.db import models
from django.db.models import F, Q

from catalogs.card_criteria import Discrepancy, Origin, System
from catalogs.card_fields import (
    CardAddress,
    CardPeriod,
    CardSubject,
    address_constraints,
    choice_constraint,
    discrepancy_constraint,
    discrepancy_field,
    mapping_constraints,
    origin_constraint,
    origin_field,
    subject_constraints,
)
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

    systems = models.CharField(
        "Система", max_length=12, choices=System, null=True, blank=True
    )
    discrepancies = discrepancy_field()
    systems_origin = models.CharField(
        max_length=12, choices=Origin, null=True, blank=True
    )
    discrepancies_origin = models.CharField(
        max_length=12, choices=Origin, null=True, blank=True
    )
    employees = models.ManyToManyField(
        "catalogs.Employee",
        through="DocumentEmployee",
        related_name="documents",
        blank=True,
    )
    equipments = models.ManyToManyField(
        "catalogs.Equipment",
        through="DocumentEquipment",
        related_name="documents",
        blank=True,
    )

    class Meta:
        permissions = [("correct_archive", "Корректировать чужие архивные регистрации")]
        constraints = [
            period_constraint("document_period_pair"),
            choice_constraint(
                "systems", System.values, "document_systems_choice", nullable=True
            ),
            discrepancy_constraint("document_discrepancies_choice"),
            choice_constraint(
                "systems_origin",
                Origin.values,
                "document_systems_origin_choice",
                nullable=True,
            ),
            choice_constraint(
                "discrepancies_origin",
                Origin.values,
                "document_discrepancies_origin_choice",
                nullable=True,
            ),
            models.CheckConstraint(
                name="document_systems_origin_pair",
                condition=Q(systems__isnull=True, systems_origin__isnull=True)
                | Q(systems__isnull=False, systems_origin__isnull=False),
            ),
            models.CheckConstraint(
                name="document_discrepancies_origin_pair",
                condition=Q(discrepancies=[], discrepancies_origin__isnull=True)
                | (~Q(discrepancies=[]) & Q(discrepancies_origin__isnull=False)),
            ),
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
    def discrepancy_labels(self):
        return [Discrepancy(code).label for code in self.discrepancies]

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


class DocumentSubject(CardSubject):
    document = models.ForeignKey(
        Document, on_delete=models.PROTECT, related_name="subjects"
    )
    origin = origin_field()

    class Meta:
        constraints = subject_constraints("document_subject", "document") + [
            origin_constraint("document_subject")
        ]
        indexes = [
            models.Index(fields=["code", "document"], name="document_subject_lookup")
        ]


class DocumentEmployee(CardAddress):
    document = models.ForeignKey(
        Document, on_delete=models.PROTECT, related_name="employee_links"
    )
    employee = models.ForeignKey(
        "catalogs.Employee", on_delete=models.PROTECT, related_name="+"
    )
    origin = origin_field()

    class Meta:
        constraints = address_constraints(
            "document_employee", "document", "employee"
        ) + [origin_constraint("document_employee")]
        indexes = [
            models.Index(
                fields=["employee", "document"], name="document_employee_lookup"
            )
        ]


class DocumentEmployeeSubject(CardPeriod):
    link = models.ForeignKey(
        DocumentEmployee, on_delete=models.CASCADE, related_name="subject_links"
    )
    subject = models.ForeignKey(
        DocumentSubject, on_delete=models.CASCADE, related_name="employee_links"
    )
    origin = origin_field()

    class Meta:
        constraints = mapping_constraints("document_employee_subject") + [
            origin_constraint("document_employee_subject")
        ]
        indexes = [
            models.Index(fields=["subject", "link"], name="doc_emp_subject_lookup")
        ]


class DocumentEquipment(CardAddress):
    document = models.ForeignKey(
        Document, on_delete=models.PROTECT, related_name="equipment_links"
    )
    equipment = models.ForeignKey(
        "catalogs.Equipment", on_delete=models.PROTECT, related_name="+"
    )
    origin = origin_field()

    class Meta:
        constraints = address_constraints(
            "document_equipment", "document", "equipment"
        ) + [origin_constraint("document_equipment")]
        indexes = [
            models.Index(
                fields=["equipment", "document"], name="document_equipment_lookup"
            )
        ]


class DocumentEquipmentSubject(CardPeriod):
    link = models.ForeignKey(
        DocumentEquipment, on_delete=models.CASCADE, related_name="subject_links"
    )
    subject = models.ForeignKey(
        DocumentSubject, on_delete=models.CASCADE, related_name="equipment_links"
    )
    origin = origin_field()

    class Meta:
        constraints = mapping_constraints("document_equipment_subject") + [
            origin_constraint("document_equipment_subject")
        ]
        indexes = [
            models.Index(fields=["subject", "link"], name="doc_eq_subject_lookup")
        ]
