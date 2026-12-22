from django.utils import timezone
from rest_framework import serializers

from core.permissions import is_super_admin
from teams.serializers import PlayerChipSerializer, TeamChipSerializer

from .models import Award, NewsArticle


class NewsArticleSerializer(serializers.ModelSerializer):
    author_name = serializers.SerializerMethodField()
    sport_slug = serializers.CharField(source="sport.slug", read_only=True, allow_null=True)

    class Meta:
        model = NewsArticle
        fields = ["id", "sport", "sport_slug", "author", "author_name", "title", "slug", "body",
                  "cover_image", "status", "published_at", "created_at", "updated_at"]
        read_only_fields = ["author", "published_at", "created_at", "updated_at"]

    def get_author_name(self, obj) -> str:
        return f"{obj.author.first_name} {obj.author.last_name}".strip() or obj.author.email

    def validate(self, attrs):
        user = self.context["request"].user
        sport = attrs.get("sport", getattr(self.instance, "sport", None))
        if not is_super_admin(user):
            if sport is None:
                raise serializers.ValidationError({"sport": "Only a Super Admin publishes general news."})
            if sport.id != user.sport_id:
                raise serializers.ValidationError({"sport": "You can only publish for your own sport."})
        return attrs

    def _publish_date(self, validated_data, instance=None):
        new_status = validated_data.get("status", getattr(instance, "status", None))
        if new_status == NewsArticle.Status.PUBLISHED and not getattr(instance, "published_at", None):
            validated_data["published_at"] = timezone.now()
        elif new_status == NewsArticle.Status.DRAFT:
            validated_data["published_at"] = None

    def create(self, validated_data):
        validated_data["author"] = self.context["request"].user
        self._publish_date(validated_data)
        return super().create(validated_data)

    def update(self, instance, validated_data):
        self._publish_date(validated_data, instance)
        return super().update(instance, validated_data)


class AwardSerializer(serializers.ModelSerializer):
    player_detail = PlayerChipSerializer(source="player", read_only=True)
    team_detail = TeamChipSerializer(source="team", read_only=True)
    competition_name = serializers.CharField(source="competition.name", read_only=True, allow_null=True)

    class Meta:
        model = Award
        fields = ["id", "title", "award_type", "competition", "competition_name", "match", "player",
                  "player_detail", "team", "team_detail", "description", "awarded_by", "created_at"]
        read_only_fields = ["awarded_by", "created_at"]

    def validate(self, attrs):
        get = lambda f: attrs.get(f, getattr(self.instance, f, None))  # noqa: E731
        award_type, comp, match = get("award_type"), get("competition"), get("match")
        player, team = get("player"), get("team")
        if award_type == Award.AwardType.COMPETITION and (comp is None or match is not None):
            raise serializers.ValidationError({"competition": "Competition awards need a competition only."})
        if award_type == Award.AwardType.MATCH and (match is None or comp is not None):
            raise serializers.ValidationError({"match": "Match awards need a match only."})
        if player is None and team is None:
            raise serializers.ValidationError({"player": "Give a player and/or a team."})
        sport_id = comp.sport_id if comp else match.sport_id
        if team and team.sport_id != sport_id:
            raise serializers.ValidationError({"team": "Team plays another sport."})
        user = self.context["request"].user
        if not is_super_admin(user) and user.sport_id != sport_id:
            raise serializers.ValidationError("You can only give awards in your own sport.")
        return attrs

    def create(self, validated_data):
        validated_data["awarded_by"] = self.context["request"].user
        return super().create(validated_data)
