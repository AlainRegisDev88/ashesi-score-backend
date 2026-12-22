from django.contrib import admin

from .models import Manager, Player, SquadMembership, Team


@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
    list_display = ("name", "short_name", "sport", "is_active")
    list_filter = ("sport", "is_active")
    search_fields = ("name", "short_name")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(Manager)
class ManagerAdmin(admin.ModelAdmin):
    list_display = ("first_name", "last_name", "team", "is_active")
    search_fields = ("first_name", "last_name")


@admin.register(Player)
class PlayerAdmin(admin.ModelAdmin):
    list_display = ("first_name", "last_name", "slug", "is_active")
    search_fields = ("first_name", "last_name")
    prepopulated_fields = {"slug": ("first_name", "last_name")}


@admin.register(SquadMembership)
class SquadMembershipAdmin(admin.ModelAdmin):
    list_display = ("player", "team", "position", "jersey_number", "start_date", "end_date")
    list_filter = ("sport", "team")
    search_fields = ("player__first_name", "player__last_name", "team__name")
