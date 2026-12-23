import csv

from django import forms
from django.contrib import admin, messages
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, OuterRef, Subquery
from django.db.models.functions import Coalesce
from django.shortcuts import redirect, render
from django.urls import path
from django.utils import timezone

from .imports import FILES, MAX_FILE_BYTES, accept, lock_catalogs, parse_files
from .models import (
    CatalogImport,
    Department,
    Direction,
    DocumentKind,
    Employee,
    Equipment,
    OperationKind,
    Organization,
    Position,
    WorkwearItem,
    current_equipment,
)
from .scope import department_organizations, used_tree_ids


class LockedCatalogAdmin(admin.ModelAdmin):
    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        with transaction.atomic():
            if request.method == "POST":
                lock_catalogs()
            return super().changeform_view(request, object_id, form_url, extra_context)

    def has_delete_permission(self, request, obj=None):
        return False


class CatalogAdmin(LockedCatalogAdmin):
    """Штатный Django Admin для справочников; вместо удаления используется деактивация."""

    list_display = ("name", "is_active")
    search_fields = ("name",)
    list_filter = ("is_active",)
    ordering = ("name", "pk")


class CodedCatalogAdmin(CatalogAdmin):
    """Код задаётся при создании; после сохранения меняют только имя и активность."""

    list_display = ("name", "code", "is_active")
    search_fields = ("name", "code")

    def get_readonly_fields(self, request, obj=None):
        return ("code",) if obj else ()


admin.site.register(Direction, CodedCatalogAdmin)


class OrganizationForm(forms.ModelForm):
    class Meta:
        model = Organization
        fields = ("name", "external_id", "is_active")

    def clean_external_id(self):
        value = self.cleaned_data["external_id"]
        return value.strip().casefold() if value else None


@admin.register(Organization)
class OrganizationAdmin(CatalogAdmin):
    form = OrganizationForm
    list_display = ("name", "external_id", "is_active")
    search_fields = ("name", "external_id")

    def get_readonly_fields(self, request, obj=None):
        return (
            ("last_seen_import", "external_id")
            if obj and obj.external_id
            else ("last_seen_import",)
        )


class SourceAdmin(CatalogAdmin):
    def get_readonly_fields(self, request, obj=None):
        return (
            ("last_seen_import", "external_id")
            if obj and obj.external_id
            else ("last_seen_import",)
        )


admin.site.register(Position, SourceAdmin)


class DepartmentForm(forms.ModelForm):
    class Meta:
        model = Department
        fields = "__all__"

    def clean_parent(self):
        parent = self.cleaned_data["parent"]
        current = parent
        seen = {self.instance.pk} if self.instance.pk else set()
        while current:
            if current.pk in seen:
                raise forms.ValidationError("Циклическая иерархия подразделений.")
            seen.add(current.pk)
            current = current.parent
        return parent


class DepartmentOrganizationFilter(admin.SimpleListFilter):
    title = "Организация (фактическая)"
    parameter_name = "actual_organization"

    def lookups(self, request, model_admin):
        return list(Organization.objects.order_by("name").values_list("pk", "name"))

    def queryset(self, request, queryset):
        if self.value():
            direct = {
                dept
                for dept, orgs in department_organizations().items()
                if self.value() in {str(org) for org in orgs}
            }
            return queryset.filter(pk__in=used_tree_ids(direct))
        return queryset


class DepartmentUsageFilter(admin.SimpleListFilter):
    title = "Использование"
    parameter_name = "usage"

    def lookups(self, request, model_admin):
        return (
            ("direct", "Используется"),
            ("parent", "Родительский узел"),
            ("retained", "Вне текущей структуры"),
        )

    def queryset(self, request, queryset):
        direct = set(department_organizations())
        if self.value() == "direct":
            return queryset.filter(pk__in=direct)
        if self.value() == "parent":
            return queryset.filter(pk__in=used_tree_ids(direct) - direct)
        if self.value() == "retained":
            return queryset.exclude(pk__in=used_tree_ids(direct))
        return queryset


@admin.register(Department)
class DepartmentAdmin(SourceAdmin):
    form = DepartmentForm
    list_display = (
        "name",
        "code",
        "parent",
        "employee_count",
        "equipment_count",
        "is_active",
    )
    list_select_related = ("parent",)
    list_filter = ("is_active", DepartmentOrganizationFilter, DepartmentUsageFilter)
    search_fields = ("name", "code")

    def get_queryset(self, request):
        def count(query):
            return Coalesce(
                Subquery(
                    query.filter(department_id=OuterRef("pk"))
                    .order_by()
                    .values("department_id")
                    .annotate(total=Count("pk"))
                    .values("total")
                ),
                0,
            )

        return (
            super()
            .get_queryset(request)
            .annotate(
                employee_total=count(Employee.objects.filter(is_active=True)),
                equipment_total=count(current_equipment()),
            )
        )

    @admin.display(description="Сотрудники", ordering="employee_total")
    def employee_count(self, obj):
        return obj.employee_total

    @admin.display(description="Техника", ordering="equipment_total")
    def equipment_count(self, obj):
        return obj.equipment_total


class EquipmentStatusFilter(admin.SimpleListFilter):
    title = "Состояние закрепления"
    parameter_name = "assignment"

    def lookups(self, request, model_admin):
        return (
            ("assigned", "Закреплена"),
            ("retired", "Выбыла"),
            ("incomplete", "Требует проверки"),
        )

    def queryset(self, request, queryset):
        if self.value() == "assigned":
            return queryset.filter(organization__isnull=False, department__isnull=False)
        if self.value() == "retired":
            return queryset.filter(organization__isnull=True, department__isnull=True)
        if self.value() == "incomplete":
            return queryset.exclude(
                organization__isnull=True, department__isnull=True
            ).exclude(organization__isnull=False, department__isnull=False)
        return queryset


@admin.register(Equipment)
class EquipmentAdmin(SourceAdmin):
    list_display = (
        "name",
        "type_name",
        "gov_number",
        "inv_number",
        "organization",
        "department",
        "assignment_status",
        "is_active",
    )
    search_fields = ("name", "gov_number", "inv_number", "type_name")
    list_filter = (
        "is_active",
        "organization",
        "type_name",
        EquipmentStatusFilter,
        ("department", admin.RelatedOnlyFieldListFilter),
    )
    list_select_related = ("organization", "department")
    autocomplete_fields = ("organization", "department")

    @admin.display(description="Закрепление")
    def assignment_status(self, obj):
        if obj.organization_id is None and obj.department_id is None:
            return "Выбыла"
        if obj.organization_id is None or obj.department_id is None:
            return "Требует проверки"
        return "Закреплена"


class MissingEmployeeFilter(admin.SimpleListFilter):
    title = "Наличие в 1С"
    parameter_name = "source"

    def lookups(self, request, model_admin):
        return (("missing", "Нет в последнем пакете"), ("manual", "Без импорта"))

    def queryset(self, request, queryset):
        if self.value() == "missing":
            latest = CatalogImport.objects.values("pk")[:1]
            return queryset.filter(last_seen_import__isnull=False).exclude(
                last_seen_import_id__in=latest
            )
        if self.value() == "manual":
            return queryset.filter(last_seen_import__isnull=True)
        return queryset


@admin.register(Employee)
class EmployeeAdmin(LockedCatalogAdmin):
    list_display = (
        "full_name",
        "personnel_number",
        "organization",
        "position",
        "department",
        "is_active",
        "last_seen_import",
    )
    search_fields = ("full_name", "personnel_number")
    list_filter = (
        "organization",
        "is_active",
        MissingEmployeeFilter,
        ("department", admin.RelatedOnlyFieldListFilter),
    )
    list_select_related = ("organization", "last_seen_import", "position", "department")
    autocomplete_fields = ("organization", "position", "department")

    def get_readonly_fields(self, request, obj=None):
        fields = ["last_seen_import"]
        if obj:
            fields.append("organization")
            if obj.employee_guid:
                fields.append("employee_guid")
        return fields


class ImportForm(forms.Form):
    source_date = forms.DateField(label="Дата выгрузки", initial=timezone.localdate)
    positions = forms.FileField(label="Positions.csv")
    units = forms.FileField(label="Units.csv")
    employees = forms.FileField(label="Employees.csv")
    equipment = forms.FileField(label="Equipment.csv")

    def package(self):
        files = {}
        for name in FILES:
            upload = self.cleaned_data[name.removesuffix(".csv").lower()]
            if upload.size > MAX_FILE_BYTES:
                raise ValidationError("Превышен размер файла выгрузки.")
            files[name] = upload.read()
        return parse_files(files)


@admin.register(CatalogImport)
class CatalogImportAdmin(admin.ModelAdmin):
    list_display = ("source_date", "accepted_at", "employee_count", "accepted_by")
    list_select_related = ("accepted_by",)
    change_list_template = "admin/catalogs/catalogimport/change_list.html"

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def can_import(self, request):
        return self.has_view_permission(request) and request.user.has_perm(
            "catalogs.import_catalogs"
        )

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(
            request, {**(extra_context or {}), "can_import": self.can_import(request)}
        )

    def get_urls(self):
        return [
            path(
                "import/",
                self.admin_site.admin_view(self.import_view),
                name="catalogs_import",
            ),
            *super().get_urls(),
        ]

    def import_view(self, request):
        if not self.can_import(request):
            raise PermissionDenied
        form = ImportForm(request.POST or None, request.FILES or None)
        report, token = None, None
        if request.method == "POST" and form.is_valid():
            try:
                package = form.package()
                source_date = form.cleaned_data["source_date"]
                identity = [
                    str(request.user.pk),
                    source_date.isoformat(),
                    package["hashes"],
                ]
                if request.POST.get("apply"):
                    payload = signing.loads(
                        request.POST["apply"], salt="catalog-import", max_age=900
                    )
                    if payload[0] != identity:
                        raise ValidationError("Комплект изменился. Повторите проверку.")
                    accept(
                        package,
                        source_date,
                        apply=True,
                        actor=request.user,
                        expected=payload[1],
                    )
                    self.message_user(request, "Справочники приняты.", messages.SUCCESS)
                    return redirect("admin:catalogs_catalogimport_changelist")
                report = accept(package, source_date)
                token = signing.dumps([identity, report], salt="catalog-import")
            except (
                ValidationError,
                OSError,
                UnicodeError,
                csv.Error,
                signing.BadSignature,
            ) as exc:
                form.add_error(
                    None,
                    exc
                    if isinstance(exc, ValidationError)
                    else "Ошибка файла или подтверждения. Повторите проверку.",
                )
        return render(
            request,
            "admin/catalogs/catalogimport/import.html",
            {
                **self.admin_site.each_context(request),
                "title": "Импорт справочников 1С",
                "form": form,
                "report": {k: v for k, v in report.items() if k != "state"}
                if report
                else None,
                "token": token,
            },
        )


@admin.register(WorkwearItem)
class WorkwearItemAdmin(CodedCatalogAdmin):
    list_display = ("name", "code", "interval_days", "is_active")


admin.site.register(OperationKind, CodedCatalogAdmin)
admin.site.register(DocumentKind, CodedCatalogAdmin)
