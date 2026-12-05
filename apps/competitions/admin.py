from django.contrib import admin

from .models import (
    Competition,
    CompetitionStage,
    CompetitionTeam,
    KnockoutTie,
    RankingRule,
    StageGroup,
    StageGroupTeam,
)


class CompetitionTeamInline(admin.TabularInline):
    model = CompetitionTeam
    extra = 0


class RankingRuleInline(admin.TabularInline):
    model = RankingRule
    extra = 0


@admin.register(Competition)
class CompetitionAdmin(admin.ModelAdmin):
    list_display = ("name", "sport", "competition_type", "status", "start_date", "end_date")
    list_filter = ("sport", "competition_type", "status")
    search_fields = ("name",)
    inlines = [CompetitionTeamInline, RankingRuleInline]


admin.site.register([CompetitionStage, StageGroup, StageGroupTeam, KnockoutTie, RankingRule])
