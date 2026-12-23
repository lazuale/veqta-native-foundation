from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError

from catalogs.forms import (
    FilterForm,
    catalog_choices,
    clean_name_fields,
    context_choices,
    validate_context,
)
from catalogs.models import Direction, DocumentKind, Organization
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
            "document_kind",
            "number",
            "document_date",
            "organizations",
            "departments",
            "period_start",
            "period_end",
            "context_note",
        ]
        labels = {"number": "Номер оригинала"}
        widgets = {
            "document_date": date_widget(),
            "period_start": date_widget(),
            "period_end": date_widget(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, model in (
            ("direction", Direction),
            ("document_kind", DocumentKind),
            ("organizations", Organization),
        ):
            catalog_choices(self, name, model)
        context_choices(self)
        if self.instance.pk:
            self.fields.pop("file")
            self.fields["reason"].required = True
        else:
            self.fields.pop("reason")

    def clean(self):
        data = super().clean()
        validate_context(self, data)
        return data

    def clean_file(self):
        upload = self.cleaned_data["file"]
        if upload.size > settings.MAX_ORIGINAL_BYTES:
            raise ValidationError(
                "Размер оригинала превышает допустимый предел (%(size)s байт).",
                params={"size": settings.MAX_ORIGINAL_BYTES},
            )
        return upload


class ContextOriginalForm(DocumentForm):
    """Форма оригинала, контекст которой наследуется от работы."""

    class Meta(DocumentForm.Meta):
        fields = ["file", "document_kind", "number", "document_date", "context_note"]
        widgets = {"document_date": date_widget()}


class DocumentFilter(FilterForm):
    """Фильтры реквизитов и даты самого документа, а не момента регистрации."""

    context_model = Document

    q = forms.CharField(
        label="Поиск",
        required=False,
        max_length=200,
        widget=forms.TextInput(
            attrs={
                "type": "search",
                "placeholder": "№ VEQTA, номер документа, название, организация",
                "class": "form-control border-start-0",
            }
        ),
    )
    sort = forms.ChoiceField(
        label="Сортировка",
        required=False,
        choices=[
            ("", "Новые регистрации"),
            ("old", "Старые регистрации"),
            ("date_desc", "Дата оригинала: новые"),
            ("date_asc", "Дата оригинала: старые"),
        ],
    )
    document_kind = forms.ModelChoiceField(
        label="Вид документа",
        queryset=DocumentKind.objects.order_by("name"),
        empty_label="Все виды",
        required=False,
    )
    number = forms.CharField(label="Номер оригинала", required=False, max_length=255)
    document_date = forms.DateField(
        label="Дата документа", required=False, widget=date_widget()
    )


def document_name_preview(query, form):
    """Предпросмотр вычисляется из разрешённых реквизитов, без записи."""
    try:
        data = clean_name_fields(
            query, form, ("document_kind", "number", "document_date")
        )
        original = (
            getattr(form.instance, "original_name", "")
            or query.get("preview_original", "")[:255]
        )
        return document_name(
            data["document_kind"],
            data["number"],
            data["document_date"],
            data["organizations"],
            data["departments"],
            data["period_start"],
            data["period_end"],
            original,
        )
    except ValidationError:
        return ""
