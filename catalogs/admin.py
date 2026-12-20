from django import forms
from django.contrib import admin

from .models import Direction, Organization, Site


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
