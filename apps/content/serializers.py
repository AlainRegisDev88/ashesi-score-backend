from django.utils import timezone
from rest_framework import serializers

from core.serializers import current_value

from .models import Award, NewsArticle


class NewsArticleSerializer(serializers.ModelSerializer):
    author_name = serializers.SerializerMethodField()

    class Meta:
        model = NewsArticle
        fields = [
            "id", "sport", "author", "author_name", "title", "slug", "body", "cover_image",
            "status", "published_at", "created_at", "updated_at",
        ]
        read_only_fields = ["author", "created_at", "updated_at"]

    def get_author_name(self, obj):
        return obj.author.get_full_name() or obj.author.email

    def validate(self, attrs):
        # Publishing without a date stamps it now (DB requires published_at).
        if current_value(self, attrs, "status") == NewsArticle.Status.PUBLISHED and not current_value(
            self, attrs, "published_at"
        ):
            attrs["published_at"] = timezone.now()
        return attrs


class AwardSerializer(serializers.ModelSerializer):
    class Meta:
        model = Award
        fields = [
            "id", "title", "award_type", "competition", "match", "player", "team",
            "description", "awarded_by", "created_at",
        ]
        read_only_fields = ["awarded_by", "created_at"]

    def validate(self, attrs):
        award_type = current_value(self, attrs, "award_type")
        competition = current_value(self, attrs, "competition")
        match = current_value(self, attrs, "match")
        if award_type == Award.AwardType.COMPETITION and (competition is None or match is not None):
            raise serializers.ValidationError("A COMPETITION award needs a competition and no match.")
        if award_type == Award.AwardType.MATCH and (match is None or competition is not None):
            raise serializers.ValidationError("A MATCH award needs a match and no competition.")
        if current_value(self, attrs, "player") is None and current_value(self, attrs, "team") is None:
            raise serializers.ValidationError("An award goes to a player, a team, or both.")
        return attrs
