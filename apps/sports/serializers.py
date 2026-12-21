from rest_framework import serializers

from .models import RULES_FIELDS, EventType, Position, Sport


class SportSerializer(serializers.ModelSerializer):
    class Meta:
        model = Sport
        fields = [
            "id", "name", "slug", "clock_direction", "period_label", "starters_count",
            "points_for_win", "points_for_draw", *RULES_FIELDS, "is_active",
        ]


class PositionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Position
        fields = ["id", "sport", "name", "code"]


class EventTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = EventType
        fields = [
            "id", "sport", "name", "code", "points", "credits_opponent",
            "related_player_role", "is_shootout", "is_active",
        ]
