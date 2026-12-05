from django.contrib import admin

from .models import LineupEntry, Match, MatchEvent, MatchReporter, Venue


class MatchReporterInline(admin.TabularInline):
    model = MatchReporter
    extra = 0


@admin.register(Venue)
class VenueAdmin(admin.ModelAdmin):
    list_display = ("name", "capacity", "is_active")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Match)
class MatchAdmin(admin.ModelAdmin):
    list_display = ("id", "home_team", "away_team", "sport", "competition", "status",
                    "scheduled_at", "home_score", "away_score")
    list_filter = ("status", "sport", "competition", "coverage_tier")
    search_fields = ("home_team__name", "away_team__name")
    inlines = [MatchReporterInline]


@admin.register(MatchEvent)
class MatchEventAdmin(admin.ModelAdmin):
    list_display = ("match", "event_type", "team", "player", "period", "clock_seconds", "is_voided")
    list_filter = ("is_voided",)

    def has_delete_permission(self, request, obj=None):
        return False  # void instead


admin.site.register(LineupEntry)
