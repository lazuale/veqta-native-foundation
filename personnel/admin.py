from django.contrib import admin

from .models import Employee, PersonnelImport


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
