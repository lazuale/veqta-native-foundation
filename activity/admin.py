from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin
from django.contrib.auth.models import Group

from .models import Direction, DocumentKind, OperationKind, Organization, Site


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


admin.site.register([Direction, OperationKind, DocumentKind], CodedCatalogAdmin)
admin.site.register([Organization, Site], CatalogAdmin)


class RestrictedGroupAdmin(GroupAdmin):
    """Изменять состав полномочий групп может только суперпользователь."""

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser


admin.site.unregister(Group)
admin.site.register(Group, RestrictedGroupAdmin)
