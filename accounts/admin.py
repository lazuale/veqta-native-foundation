from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin, UserAdmin
from django.contrib.auth.forms import AdminUserCreationForm, UserChangeForm
from django.contrib.auth.models import Group

from shared.search import search_named

from .models import User


class AccountCreationForm(AdminUserCreationForm):
    """Штатная форма создания пользователя для accounts.User."""

    class Meta(AdminUserCreationForm.Meta):
        model = User


class AccountChangeForm(UserChangeForm):
    """Штатная форма изменения пользователя для accounts.User."""

    class Meta(UserChangeForm.Meta):
        model = User


@admin.register(User)
class AccountAdmin(UserAdmin):
    """Штатное управление учётными записями только техническим суперпользователем."""

    form = AccountChangeForm
    add_form = AccountCreationForm
    list_display = ("username", "first_name", "last_name", "is_staff", "is_active")
    fieldsets = (
        (None, {"fields": ("username", "password")}),
        ("Имя сотрудника", {"fields": ("first_name", "last_name")}),
        (
            "Доступ",
            {
                "fields": (
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "groups",
                    "user_permissions",
                )
            },
        ),
        (
            "История учётной записи",
            {"fields": ("last_login", "date_joined"), "classes": ("collapse",)},
        ),
    )
    readonly_fields = ("last_login", "date_joined")
    exclude = ("email",)
    search_fields = ("username", "first_name", "last_name")

    def get_search_results(self, request, queryset, search_term):
        return (
            search_named(
                queryset,
                search_term,
                ("username", "last_name", "first_name"),
                order="username",
            ),
            False,
        )

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return False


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
