from rest_framework import serializers

from .models import EventType, Position, ScoringMode, Sport
from .rules import effective, set_rule_errors


class PositionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Position
        fields = ["id", "sport", "code", "name"]


class EventTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = EventType
        fields = ["id", "sport", "code", "name", "points", "credits_opponent", "is_shootout",
                  "player_required", "related_player_role", "is_active"]


class SportSerializer(serializers.ModelSerializer):
    class Meta:
        model = Sport
        fields = [
            "id", "name", "slug", "scoring_mode", "has_clock", "clock_direction", "period_label",
            "starters_count", "points_for_win", "points_for_draw", "points_for_narrow_win",
            "points_for_narrow_loss", "is_active",
            "coverage_tier", "period_count", "period_length_seconds", "has_stoppage_time",
            "extra_time_enabled", "extra_time_period_length_seconds", "extra_time_max_periods",
            "shootout_enabled", "set_points_target", "deciding_set_points_target", "set_win_margin",
            "sets_to_win",
        ]
        read_only_fields = ["sets_to_win"]

    def validate(self, attrs):
        enabled = attrs.get("extra_time_enabled", getattr(self.instance, "extra_time_enabled", False))
        length = attrs.get("extra_time_period_length_seconds",
                           getattr(self.instance, "extra_time_period_length_seconds", None))
        if enabled and not length:
            raise serializers.ValidationError(
                {"extra_time_period_length_seconds": "Required when extra time is enabled."})
        get = effective(attrs, self.instance)
        uses_sets = (get("scoring_mode") or ScoringMode.POINTS) == ScoringMode.SETS
        name = attrs.get("name") or getattr(self.instance, "name", "This sport")
        errors = set_rule_errors(uses_sets, get, name)
        if uses_sets and get("points_for_draw") is not None:
            errors["points_for_draw"] = "Set-based sports have no draws; leave this empty."
        if not uses_sets:
            for f in ("points_for_narrow_win", "points_for_narrow_loss"):
                if get(f) is not None:
                    errors[f] = "Only set-based sports use narrow win/loss points."
        if errors:
            raise serializers.ValidationError(errors)
        if uses_sets:
            attrs["points_for_draw"] = None  # the model's default (1) would allow draws
        return attrs


class SportDetailSerializer(SportSerializer):
    positions = PositionSerializer(many=True, read_only=True)
    event_types = EventTypeSerializer(many=True, read_only=True)
    ranking_rule_templates = serializers.SerializerMethodField()

    class Meta(SportSerializer.Meta):
        fields = SportSerializer.Meta.fields + ["positions", "event_types", "ranking_rule_templates"]

    def get_ranking_rule_templates(self, obj) -> list[dict]:
        return [{"id": r.id, "priority": r.priority, "criterion": r.criterion}
                for r in obj.ranking_rule_templates.all()]
