from django import forms
from django.contrib import admin, messages
from django.contrib.admin.utils import unquote
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from catalogs.admin import CodedCatalogAdmin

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

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        line_admin = self.admin_site.get_model_admin(WorkwearLine)
        if obj and obj.registered and line_admin.has_view_permission(request):
            return (*fields, "lines_link")
        return fields

    @admin.display(description="Состав заявки")
    def lines_link(self, obj):
        url = reverse("admin:workwear_workwearline_changelist")
        return format_html(
            '<a href="{}?request__id__exact={}">Открыть строки заявки</a>', url, obj.pk
        )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj) and (
            obj is None or obj.registered
        )

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        # Дату и состав зарегистрированной заявки изменяем под одной блокировкой.
        with transaction.atomic():
            if request.method == "POST" and object_id:
                obj = self.get_object(request, unquote(object_id))
                if obj and self.has_change_permission(request, obj):
                    lock_request(obj.pk)
            return super().changeform_view(request, object_id, form_url, extra_context)


def lock_request(pk):
    WorkwearRequest.objects.select_for_update().filter(pk=pk).first()


class LineCorrectionForm(forms.ModelForm):
    """Факт из истории исправляется независимо от текущей кадровой выгрузки."""

    class Meta:
        model = WorkwearLine
        fields = ("request", "employee", "item")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if "request" in self.fields:
            self.fields["request"].queryset = WorkwearRequest.objects.filter(
                registered_at__isnull=False
            )

    def clean(self):
        data = super().clean()
        req = self.instance.request if self.instance.pk else data.get("request")
        employee, item = data.get("employee"), data.get("item")
        if not req or not employee or not item:
            return data
        if employee.organization_id != req.organization_id:
            self.add_error(
                "employee", "Сотрудник должен принадлежать организации заявки."
            )
        # На форме коррекции заявка readonly: штатная проверка UNIQUE исключает это поле.
        if (
            WorkwearLine.objects.filter(request=req, employee=employee, item=item)
            .exclude(pk=self.instance.pk)
            .exists()
        ):
            raise ValidationError("Эта позиция для сотрудника уже есть в заявке.")
        return data


@admin.register(WorkwearLine)
class WorkwearLineAdmin(admin.ModelAdmin):
    """Пагинируемый штатный Admin: один POST — одна строка, не вся заявка."""

    form = LineCorrectionForm
    list_display = ("request", "employee", "item")
    list_filter = ("request__organization", "item")
    list_select_related = ("request", "employee", "item")
    search_fields = (
        "=request__id",
        "employee__personnel_number",
        "employee__full_name",
        "item__name",
    )
    ordering = ("pk",)
    list_per_page = 100
    raw_id_fields = ("request",)
    autocomplete_fields = ("employee", "item")
    # Массовое удаление не позволяет проверять непустой состав построчно.
    actions = None

    def get_queryset(self, request):
        return (
            super().get_queryset(request).filter(request__registered_at__isnull=False)
        )

    def get_readonly_fields(self, request, obj=None):
        return ("request",) if obj else ()

    def has_view_permission(self, request, obj=None):
        user = request.user
        return super().has_view_permission(request, obj) and (
            user.has_perm("workwear.view_workwearrequest")
            or user.has_perm("workwear.change_workwearrequest")
        )

    def has_add_permission(self, request):
        return super().has_add_permission(request) and request.user.has_perm(
            "workwear.change_workwearrequest"
        )

    def has_change_permission(self, request, obj=None):
        return super().has_change_permission(request, obj) and request.user.has_perm(
            "workwear.change_workwearrequest"
        )

    def has_delete_permission(self, request, obj=None):
        return super().has_delete_permission(request, obj) and request.user.has_perm(
            "workwear.change_workwearrequest"
        )

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        with transaction.atomic():
            if request.method == "POST":
                if object_id:
                    obj = self.get_object(request, unquote(object_id))
                    if obj and self.has_change_permission(request, obj):
                        lock_request(obj.request_id)
                elif self.has_add_permission(request):
                    # Неверный ID отклонит штатное поле формы; блокируем только валидный PK.
                    try:
                        pk = forms.IntegerField(min_value=1, max_value=2**63 - 1).clean(
                            request.POST.get("request")
                        )
                    except ValidationError:
                        pk = None
                    if pk is not None:
                        lock_request(pk)
            return super().changeform_view(request, object_id, form_url, extra_context)

    def delete_view(self, request, object_id, extra_context=None):
        with transaction.atomic():
            if request.method == "POST":
                obj = self.get_object(request, unquote(object_id))
                if obj and self.has_delete_permission(request, obj):
                    lock_request(obj.request_id)
                    # Читаем состав заново после блокировки, включая конкурирующие удаления.
                    obj = self.get_object(request, unquote(object_id))
                    if (
                        obj
                        and not WorkwearLine.objects.filter(request_id=obj.request_id)
                        .exclude(pk=obj.pk)
                        .exists()
                    ):
                        self.message_user(
                            request,
                            "Зарегистрированная заявка не может быть пустой.",
                            level=messages.ERROR,
                        )
                        return redirect(
                            "admin:workwear_workwearrequest_change", obj.request_id
                        )
            return super().delete_view(request, object_id, extra_context)
