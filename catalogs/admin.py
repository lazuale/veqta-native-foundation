import csv
from contextlib import nullcontext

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

from shared.search import search_named

from .admin_filters import ActiveFilter, RelatedFilter, SimpleFilter, ValueFilter
from .imports import (
    FILES,
    MAX_FILE_BYTES,
    accept,
    confirmation_digest,
    lock_catalogs,
    parse_files,
)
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
from .scope import current_organizations, department_organizations, used_tree_ids
from .search import search_employees, search_equipment


class LockedCatalogAdmin(admin.ModelAdmin):
    show_facets = admin.ShowFacets.ALWAYS

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        with nullcontext() if request.method == "GET" else transaction.atomic():
            if request.method == "POST":
                lock_catalogs()
            return super().changeform_view(request, object_id, form_url, extra_context)

    def has_delete_permission(self, request, obj=None):
        return False


class CatalogAdmin(LockedCatalogAdmin):
    """Штатный Django Admin для справочников; вместо удаления используется деактивация."""

    list_display = ("name", "is_active")
    search_fields = ("name",)
    list_filter = (("is_active", ActiveFilter),)
    ordering = ("name", "pk")

    def get_search_results(self, request, queryset, search_term):
        return search_named(queryset, search_term, self.search_fields), False

    def get_list_filter(self, request):
        filters = super().get_list_filter(request)
        if (
            filters == CatalogAdmin.list_filter
            and "is_active__exact" not in request.GET
        ):
            values = (
                self.get_queryset(request)
                .order_by()
                .values_list("is_active", flat=True)
            )
            if len(list(values.distinct()[:2])) < 2:
                return ()
        return filters


class ClassificationAdmin(CatalogAdmin):
    """Утверждённая структура изменяется только контролируемыми миграциями."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(Direction)
class DirectionAdmin(ClassificationAdmin):
    list_display = ("name", "allows_direct", "is_active")


@admin.register(OperationKind)
class OperationKindAdmin(ClassificationAdmin):
    list_display = ("name", "direction", "is_active")


class OrganizationForm(forms.ModelForm):
    class Meta:
        model = Organization
        fields = ("name", "external_id", "is_active")

    def clean_external_id(self):
        value = self.cleaned_data["external_id"]
        return value.strip().casefold() if value else None


class SourceAdmin(CatalogAdmin):
    # Метка импорта служебная: не отображается и не принимается из POST.
    exclude = ("last_seen_import",)
    business_fields = ("name", "is_active")
    source_fields = ("external_id",)

    def get_fieldsets(self, request, obj=None):
        return (
            (None, {"fields": self.business_fields}),
            (
                "Сопоставление с 1С",
                {"fields": self.source_fields, "classes": ("collapse",)},
            ),
        )

    def get_readonly_fields(self, request, obj=None):
        fields = []
        if obj and obj.external_id:
            fields.append("external_id")
        if obj and obj.last_seen_import_id:
            fields.append("is_active")
        return fields


class OrganizationScopeFilter(admin.SimpleListFilter):
    title = "Состав справочника"
    parameter_name = "scope"

    def lookups(self, request, model_admin):
        if (
            self.value() == "archive"
            or model_admin.get_queryset(request)
            .exclude(pk__in=current_organizations().values("pk"))
            .exists()
        ):
            return (("archive", "Без действующих сотрудников и техники"),)
        return ()

    def queryset(self, request, queryset):
        current = current_organizations().values("pk")
        if self.value() == "archive":
            return queryset.exclude(pk__in=current)
        return queryset.filter(pk__in=current)

    def choices(self, changelist):
        for index, choice in enumerate(super().choices(changelist)):
            if index == 0:
                choice["display"] = "Текущие"
            yield choice


@admin.register(Organization)
class OrganizationAdmin(SourceAdmin):
    form = OrganizationForm
    list_filter = (OrganizationScopeFilter,)
    show_facets = admin.ShowFacets.NEVER
    search_fields = ("name", "external_id")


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


class DepartmentOrganizationFilter(SimpleFilter):
    title = "Организация"
    parameter_name = "actual_organization"

    def lookups(self, request, model_admin):
        return [
            (str(pk), name)
            for pk, name in current_organizations()
            .order_by("name")
            .values_list("pk", "name")
        ]

    def queryset(self, request, queryset):
        if self.value():
            direct = {
                dept
                for dept, orgs in department_organizations().items()
                if self.value() in {str(org) for org in orgs}
            }
            return queryset.filter(pk__in=used_tree_ids(direct))
        return queryset


@admin.register(Department)
class DepartmentAdmin(SourceAdmin):
    form = DepartmentForm
    business_fields = ("name", "parent", "is_active")
    source_fields = ("external_id", "code")
    list_display = (
        "name",
        "parent",
        "employee_count",
        "equipment_count",
        "is_active",
    )
    list_select_related = ("parent",)
    list_filter = (("is_active", ActiveFilter), DepartmentOrganizationFilter)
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


@admin.register(Equipment)
class EquipmentAdmin(SourceAdmin):
    business_fields = (
        "name",
        "type_name",
        "gov_number",
        "inv_number",
        "organization",
        "department",
        "is_active",
    )
    list_display = (
        "name",
        "type_name",
        "gov_number",
        "inv_number",
        "organization",
        "department",
        "is_active",
    )
    search_fields = (
        "name",
        "gov_number",
        "inv_number",
        "type_name",
        "department__name",
    )
    list_filter = (
        ("is_active", ActiveFilter),
        ("organization", RelatedFilter),
        ("type_name", ValueFilter),
        ("department", RelatedFilter),
    )
    list_select_related = ("organization", "department")
    autocomplete_fields = ("organization", "department")

    def get_search_results(self, request, queryset, search_term):
        return search_equipment(queryset, search_term), False

    def get_readonly_fields(self, request, obj=None):
        fields = super().get_readonly_fields(request, obj)
        if obj and obj.last_seen_import_id:
            return (*fields, "organization", "department")
        return fields


@admin.register(Employee)
class EmployeeAdmin(SourceAdmin):
    ordering = ("full_name", "pk")
    exclude = ("last_seen_import", "schedule")
    business_fields = (
        "full_name",
        "personnel_number",
        "organization",
        "position",
        "department",
        "is_active",
    )
    source_fields = ("employee_guid",)
    list_display = (
        "full_name",
        "personnel_number",
        "organization",
        "position",
        "department",
        "is_active",
    )
    search_fields = (
        "full_name",
        "personnel_number",
        "position__name",
        "department__name",
    )
    list_filter = (
        ("organization", RelatedFilter),
        ("is_active", ActiveFilter),
        ("department", RelatedFilter),
    )
    list_select_related = ("organization", "position", "department")
    autocomplete_fields = ("organization", "position", "department")

    def get_search_results(self, request, queryset, search_term):
        return search_employees(queryset, search_term), False

    def get_readonly_fields(self, request, obj=None):
        fields = []
        if obj:
            fields.append("organization")
            if obj.employee_guid:
                fields.append("employee_guid")
            if obj.last_seen_import_id:
                fields.append("is_active")
        return fields


class ImportForm(forms.Form):
    source_date = forms.DateField(label="Дата выгрузки", initial=timezone.localdate)
    positions = forms.FileField(label="Должности (Positions.csv)")
    units = forms.FileField(label="Подразделения (Units.csv)")
    employees = forms.FileField(label="Сотрудники (Employees.csv)")
    equipment = forms.FileField(label="Техника (Equipment.csv)")

    def package(self):
        files = {}
        for name in FILES:
            upload = self.cleaned_data[name.removesuffix(".csv").lower()]
            if upload.size > MAX_FILE_BYTES:
                raise ValidationError("Превышен размер файла выгрузки.")
            files[name] = upload.read()
        return parse_files(files)


REPORT_LABELS = {
    "organizations": "Организации",
    "departments": "Подразделения",
    "positions": "Должности",
    "employees": "Сотрудники",
    "equipment": "Техника и оборудование",
}


DETAIL_LABELS = {
    "new": "Добавлены",
    "missing": "Выпали / деактивируются по отсутствию",
    "restored": "Возвращены / активированы",
    "changed": "Изменены",
}


def report_rows(report, *, include_details=True):
    return [
        {
            "label": label,
            "total": (
                report[key]["new"] + report[key]["existing"]
                if "new" in report[key] and "existing" in report[key]
                else None
            ),
            "stats": {
                field: report[key].get(field)
                for field in (
                    "new",
                    "changed",
                    "unchanged",
                    "missing",
                    "dropped",
                    "activated",
                    "deactivated",
                )
            },
            "groups": [
                {"label": title, "rows": records}
                for group, title in DETAIL_LABELS.items()
                if include_details
                and (records := report.get("details", {}).get(key, {}).get(group))
            ],
        }
        for key, label in REPORT_LABELS.items()
        if key in report
    ]


@admin.register(CatalogImport)
class CatalogImportAdmin(admin.ModelAdmin):
    list_display = (
        "source_date",
        "accepted_at",
        "accepted_by",
        "employee_count",
        "equipment_count",
    )

    @admin.display(description="Техника в выгрузке", empty_value="—")
    def equipment_count(self, obj):
        stats = obj.manifest.get("report", {}).get("equipment", {})
        if "new" in stats and "existing" in stats:
            return stats["new"] + stats["existing"]
        return None

    list_select_related = ("accepted_by",)
    change_list_template = "admin/catalogs/catalogimport/change_list.html"
    change_form_template = "admin/catalogs/catalogimport/detail.html"

    def change_view(self, request, object_id, form_url="", extra_context=None):
        obj = self.get_object(request, object_id)
        report = obj.manifest.get("report", {}) if obj else {}
        return super().change_view(
            request,
            object_id,
            form_url,
            {
                **(extra_context or {}),
                "report": report,
                "report_rows": report_rows(
                    report, include_details=self.can_import(request)
                ),
                "hashes": obj.manifest.get("sha256", {}) if obj else {},
            },
        )

    def history_view(self, request, object_id, extra_context=None):
        # Импорт сам является неизменяемым событием, отдельная история не нужна.
        return redirect("admin:catalogs_catalogimport_change", object_id)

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
                    if request.POST.get("complete_snapshot") != "yes":
                        raise ValidationError("Подтвердите полноту выгрузки 1С.")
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
                token = signing.dumps(
                    [identity, confirmation_digest(package, source_date, report)],
                    salt="catalog-import",
                )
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
                "report": report,
                "report_rows": report_rows(report or {}),
                "token": token,
            },
        )


@admin.register(WorkwearItem)
class WorkwearItemAdmin(CatalogAdmin):
    list_display = ("name", "interval_days", "is_active")


admin.site.register(DocumentKind, ClassificationAdmin)
