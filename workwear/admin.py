from django import forms
from django.contrib import admin
from django.db import transaction
from django.forms import BaseInlineFormSet
from django.utils import timezone

from activity.admin import CodedCatalogAdmin

from .models import WorkwearItem, WorkwearLine, WorkwearRequest


@admin.register(WorkwearItem)
class WorkwearItemAdmin(CodedCatalogAdmin):
    list_display = ("name", "code", "interval_days", "is_active")


class CorrectionForm(forms.ModelForm):
    class Meta:
        model = WorkwearRequest
        fields = ("request_date",)

    def clean_request_date(self):
        value = self.cleaned_data["request_date"]
        if not value or value > timezone.localdate():
            raise forms.ValidationError(
                "Укажите фактическую дату заявки не позже сегодняшней."
            )
        return value


class CorrectionLines(BaseInlineFormSet):
    """Коррекция исторической записи не требует наличия сотрудника в текущей выгрузке."""

    def clean(self):
        super().clean()
        if any(self.errors):
            return
        count = 0
        for form in self.forms:
            data = form.cleaned_data
            if not data or data.get("DELETE"):
                continue
            employee = data.get("employee")
            if employee is None and form.instance.employee_id:
                employee = form.instance.employee
            if employee is None:
                continue
            if employee.organization_id != self.instance.organization_id:
                raise forms.ValidationError(
                    "Сотрудник должен принадлежать организации заявки."
                )
            count += 1
        if self.instance.registered and not count:
            raise forms.ValidationError(
                "Зарегистрированная заявка не может быть пустой."
            )


class CorrectionInline(admin.TabularInline):
    model = WorkwearLine
    formset = CorrectionLines
    autocomplete_fields = ("employee", "item")
    extra = 0


@admin.register(WorkwearRequest)
class WorkwearRequestAdmin(admin.ModelAdmin):
    form = CorrectionForm
    list_display = ("id", "organization", "request_date", "registered_at")
    list_filter = ("organization",)
    readonly_fields = (
        "organization",
        "created_at",
        "created_by",
        "registered_at",
        "registered_by",
    )
    inlines = (CorrectionInline,)

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj) and (
            obj is None or obj.registered
        )

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        # Все коррекции одного зарегистрированного факта сериализуются строкой заявки.
        with transaction.atomic():
            if request.method == "POST" and object_id and object_id.isdecimal():
                list(
                    self.get_queryset(request)
                    .filter(pk=int(object_id))
                    .select_for_update()
                )
            return super().changeform_view(request, object_id, form_url, extra_context)
