from django.contrib import admin

from .models import Award, NewsArticle


@admin.register(NewsArticle)
class NewsArticleAdmin(admin.ModelAdmin):
    list_display = ("title", "author", "sport", "status", "published_at")
    list_filter = ("status", "sport")
    prepopulated_fields = {"slug": ("title",)}


@admin.register(Award)
class AwardAdmin(admin.ModelAdmin):
    list_display = ("title", "award_type", "player", "team", "created_at")
    list_filter = ("award_type",)
