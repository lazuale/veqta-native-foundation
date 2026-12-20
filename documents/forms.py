from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError

from catalogs.forms import FilterForm, catalog_choices
from catalogs.models import Direction, Organization, Site
from shared.forms import StyledForm, date_widget

from .models import Document, DocumentKind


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
            "sites",
            "period_start",
            "period_end",
            "context_note",
        ]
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
            ("sites", Site),
        ):
            catalog_choices(self, name, model)
        if self.instance.pk:
            self.fields.pop("file")
            self.fields["reason"].required = True
        else:
            self.fields.pop("reason")

    def clean_file(self):
        upload = self.cleaned_data["file"]
        if upload.size > settings.MAX_ORIGINAL_BYTES:
            raise ValidationError(
                "Размер оригинала превышает допустимый предел (%(size)s байт).",
                params={"size": settings.MAX_ORIGINAL_BYTES},
            )
        return upload


class DocumentFilter(FilterForm):
    """Фильтры реквизитов и даты самого документа, а не момента регистрации."""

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
        required=False,
    )
    number = forms.CharField(label="Номер", required=False, max_length=255)
    document_date = forms.DateField(
        label="Дата документа", required=False, widget=date_widget()
    )
