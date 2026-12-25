from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError

from catalogs.card_forms import (
    clean_card,
    configure_card,
    configure_card_filters,
    validate_affiliation_filters,
)
from catalogs.forms import (
    FilterForm,
    catalog_choices,
    classification_choices,
    clean_name_fields,
    context_choices,
    validate_classification,
    validate_context,
)
from catalogs.models import Direction, DocumentKind, OperationKind, Organization
from shared.forms import StyledForm, date_widget

from .models import Document
from .naming import document_name


class DocumentForm(StyledForm, forms.ModelForm):
    """При исправлении исключает поле файла, сохраняя исходные байты."""

    reason = forms.CharField(
        label="Причина исправления", widget=forms.Textarea, required=False
    )

    class Meta:
        model = Document
        fields = [
            "file",
            "direction",
            "operation_kind",
            "document_kind",
            "document_date",
            "organizations",
            "departments",
            "period_start",
            "period_end",
            "context_note",
        ]
        widgets = {
            "document_date": date_widget(),
            "period_start": date_widget(),
            "period_end": date_widget(),
        }

    def __init__(self, *args, user=None, previous_context=None, **kwargs):
        super().__init__(*args, **kwargs)
        for name, model in (
            ("direction", Direction),
            ("document_kind", DocumentKind),
            ("organizations", Organization),
        ):
            catalog_choices(self, name, model)
        classification_choices(self)
        context_choices(self)
        if "direction" in self.fields:
            configure_card(self, user, document=True, previous_context=previous_context)
        if self.instance.pk:
            self.fields.pop("file")
            self.fields["reason"].required = True
        else:
            self.fields.pop("reason")

    def clean(self):
        data = super().clean()
        validate_context(self, data)
        validate_classification(self, data)
        clean_card(self, data)
        return data

    def clean_file(self):
        upload = self.cleaned_data["file"]
        if upload.size > settings.MAX_ORIGINAL_BYTES:
            raise ValidationError(
                "Размер файла превышает допустимый предел (%(size)s байт).",
                params={"size": settings.MAX_ORIGINAL_BYTES},
            )
        return upload


class ContextOriginalForm(DocumentForm):
    """Форма оригинала, контекст которой наследуется от работы."""

    inherited_context = {}

    address_subset = forms.JSONField(
        required=False,
        label="К кому относится документ",
        widget=forms.HiddenInput(attrs={"data-inline-subset": "1"}),
    )

    class Meta(DocumentForm.Meta):
        fields = ["file", "document_kind", "document_date", "context_note"]
        widgets = {"document_date": date_widget()}


class DocumentFilter(FilterForm):
    """Фильтры реквизитов и даты самого документа, а не момента регистрации."""

    context_model = Document

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        configure_card_filters(self, user, document=True)

    def clean(self):
        data = super().clean()
        if getattr(self, "card_forbidden_filter", False):
            raise ValidationError("Нет доступа к выбранному фильтру.")
        validate_affiliation_filters(self, data)
        return data

    q = forms.CharField(
        label="Поиск",
        required=False,
        max_length=200,
        widget=forms.TextInput(
            attrs={
                "type": "search",
                "placeholder": "№, название, организация",
                "class": "form-control border-start-0",
            }
        ),
    )
    sort = forms.ChoiceField(
        label="Сортировка",
        required=False,
        choices=[
            ("", "Сначала новые"),
            ("old", "Сначала старые"),
            ("date_desc", "По дате документа: новые"),
            ("date_asc", "По дате документа: старые"),
        ],
    )
    operation_kind = forms.ModelChoiceField(
        label="Вид операции",
        queryset=OperationKind.objects.order_by("name"),
        required=False,
    )
    document_kind = forms.ModelChoiceField(
        label="Вид документа",
        queryset=DocumentKind.objects.order_by("name"),
        empty_label="Все виды",
        required=False,
    )
    number = forms.CharField(label="Номер на документе", required=False, max_length=255)
    document_date = forms.DateField(
        label="Дата документа", required=False, widget=date_widget()
    )


def document_name_preview(query, form):
    """Предпросмотр вычисляется из разрешённых реквизитов, без записи."""
    try:
        if isinstance(form, ContextOriginalForm):
            data = {
                name: form.fields[name].clean(query.get(name))
                for name in ("document_kind", "document_date")
            }
            data.update(form.inherited_context)
        else:
            data = clean_name_fields(
                query, form, ("operation_kind", "document_kind", "document_date")
            )
        original = (
            getattr(form.instance, "original_name", "")
            or query.get("preview_original", "")[:255]
        )
        return document_name(
            data["document_kind"],
            getattr(form.instance, "number", ""),
            data["document_date"],
            data["organizations"],
            data["departments"],
            data["period_start"],
            data["period_end"],
            original,
        )
    except ValidationError:
        return ""
