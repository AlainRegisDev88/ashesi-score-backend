from django.contrib import admin

from .models import EventType, Position, Sport


class PositionInline(admin.TabularInline):
    model = Position
    extra = 0


class EventTypeInline(admin.TabularInline):
    model = EventType
    extra = 0


@admin.register(Sport)
class SportAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "clock_direction", "starters_count", "coverage_tier", "is_active")
    prepopulated_fields = {"slug": ("name",)}
    inlines = [PositionInline, EventTypeInline]
