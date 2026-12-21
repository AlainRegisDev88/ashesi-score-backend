from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import User


@admin.register(User)
class CustomUserAdmin(UserAdmin):
    """Users log in with email, so the stock username fields are replaced."""

    ordering = ("email",)
    list_display = ("email", "first_name", "last_name", "role", "sport", "is_active")
    list_filter = ("role", "is_active", "sport")
    search_fields = ("email", "first_name", "last_name")
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        ("Personal info", {"fields": ("first_name", "last_name")}),
        ("AshesiScore role", {"fields": ("role", "sport")}),
        ("Permissions", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("Important dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (None, {
            "classes": ("wide",),
            "fields": ("email", "role", "sport", "password1", "password2"),
        }),
    )
