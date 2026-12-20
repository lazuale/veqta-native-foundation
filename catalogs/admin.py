from django import forms
from django.contrib import admin

from .models import (
    Direction,
    DocumentKind,
    Employee,
    OperationKind,
    Organization,
    PersonnelImport,
    Site,
    WorkwearItem,
)


class CatalogAdmin(admin.ModelAdmin):
    """Штатный Django Admin для справочников; вместо удаления используется деактивация."""

    list_display = ("name", "is_active")
    search_fields = ("name",)
    list_filter = ("is_active",)
    ordering = ("name", "pk")

    def has_delete_permission(self, request, obj=None):
        return False


class CodedCatalogAdmin(CatalogAdmin):
    """Код задаётся при создании; после сохранения меняют только имя и активность."""

    list_display = ("name", "code", "is_active")
    search_fields = ("name", "code")

    def get_readonly_fields(self, request, obj=None):
        return ("code",) if obj else ()


admin.site.register(Direction, CodedCatalogAdmin)
admin.site.register(Site, CatalogAdmin)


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
        return ("external_id",) if obj and obj.external_id else ()


class ImportedAdmin(admin.ModelAdmin):
    """Кадровые данные меняются импортом, а не произвольной правкой справочника."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Employee)
class EmployeeAdmin(ImportedAdmin):
    list_display = (
        "full_name",
        "personnel_number",
        "organization",
        "position_name",
        "department_name",
        "last_seen_import",
    )
    search_fields = ("full_name", "personnel_number")
    list_filter = ("organization",)
    list_select_related = ("organization", "last_seen_import")


@admin.register(PersonnelImport)
class PersonnelImportAdmin(ImportedAdmin):
    list_display = ("source_date", "accepted_at", "employee_count")


@admin.register(WorkwearItem)
class WorkwearItemAdmin(CodedCatalogAdmin):
    list_display = ("name", "code", "interval_days", "is_active")


admin.site.register(OperationKind, CodedCatalogAdmin)
admin.site.register(DocumentKind, CodedCatalogAdmin)
