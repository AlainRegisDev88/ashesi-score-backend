from rest_framework import serializers

from competitions.models import CompetitionStage, CompetitionTeam
from core.serializers import current_value
from sports.models import RULES_FIELDS, EventType, copy_rules
from teams.models import SquadMembership

from .services import ensure_clock, status_timestamps
from .models import LineupEntry, Match, MatchClock, MatchEvent, MatchReporter, Venue


def has_stint(player, team, day):
    return SquadMembership.objects.filter(player=player, team=team).covering(day).exists()


def check_team_in_match(match, team, field="team"):
    if team.pk not in (match.home_team_id, match.away_team_id):
        raise serializers.ValidationError({field: "Team is not playing in this match."})


class VenueSerializer(serializers.ModelSerializer):
    class Meta:
        model = Venue
        fields = ["id", "name", "slug", "description", "capacity", "photo", "is_active"]


class MatchClockSerializer(serializers.ModelSerializer):
    elapsed_seconds = serializers.SerializerMethodField()
    display_seconds = serializers.SerializerMethodField()

    class Meta:
        model = MatchClock
        fields = [
            "match", "current_period", "is_running", "accumulated_seconds", "last_started_at",
            "added_time_seconds", "elapsed_seconds", "display_seconds", "updated_by", "updated_at",
        ]
        read_only_fields = fields

    def get_elapsed_seconds(self, obj):
        return obj.elapsed_seconds()

    def get_display_seconds(self, obj):
        return obj.display_seconds()


class ClockCorrectionSerializer(serializers.Serializer):
    elapsed_seconds = serializers.IntegerField(min_value=0, required=False)
    current_period = serializers.IntegerField(min_value=1, required=False)
    added_time_seconds = serializers.IntegerField(min_value=0, required=False)

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Send at least one value to correct.")
        return attrs


class MatchReporterSerializer(serializers.ModelSerializer):
    user_email = serializers.EmailField(source="user.email", read_only=True)

    class Meta:
        model = MatchReporter
        fields = ["id", "match", "user", "user_email", "assigned_by", "assigned_at"]
        read_only_fields = ["assigned_by", "assigned_at"]

    def validate(self, attrs):
        match = current_value(self, attrs, "match")
        user = current_value(self, attrs, "user")
        if user.role != user.Role.REPORTER:
            raise serializers.ValidationError({"user": "Only Reporters can be assigned to a match."})
        if user.sport_id != match.sport_id:
            raise serializers.ValidationError({"user": "Reporter must cover the match's sport."})
        return attrs


class LineupEntrySerializer(serializers.ModelSerializer):
    player_name = serializers.CharField(source="player.full_name", read_only=True)
    position_name = serializers.CharField(source="position.name", read_only=True, default=None)

    class Meta:
        model = LineupEntry
        fields = [
            "id", "match", "team", "player", "player_name", "position", "position_name",
            "jersey_number", "is_starter",
        ]

    def validate(self, attrs):
        match = current_value(self, attrs, "match")
        team = current_value(self, attrs, "team")
        player = current_value(self, attrs, "player")
        position = current_value(self, attrs, "position")
        check_team_in_match(match, team)
        if not has_stint(player, team, match.scheduled_at.date()):
            raise serializers.ValidationError({"player": "Player is not in this team's squad on the match date."})
        if position is not None and position.sport_id != match.sport_id:
            raise serializers.ValidationError({"position": "Position must belong to the match's sport."})
        return attrs


class MatchEventSerializer(serializers.ModelSerializer):
    event_type_name = serializers.CharField(source="event_type.name", read_only=True)
    player_name = serializers.CharField(source="player.full_name", read_only=True, default=None)
    related_player_name = serializers.CharField(
        source="related_player.full_name", read_only=True, default=None
    )

    class Meta:
        model = MatchEvent
        fields = [
            "id", "match", "event_type", "event_type_name", "team",
            "player", "player_name", "related_player", "related_player_name",
            "period", "clock_seconds", "created_by", "created_at",
            "is_voided", "voided_by", "voided_at",
        ]
        read_only_fields = ["created_by", "created_at", "is_voided", "voided_by", "voided_at"]

    def validate(self, attrs):
        if self.instance is not None and attrs.get("match", self.instance.match) != self.instance.match:
            raise serializers.ValidationError({"match": "An event cannot be moved to another match."})
        if self.instance is not None and self.instance.is_voided:
            raise serializers.ValidationError("A voided event cannot be edited.")
        match = current_value(self, attrs, "match")
        event_type = current_value(self, attrs, "event_type")
        team = current_value(self, attrs, "team")
        player = current_value(self, attrs, "player")
        related = current_value(self, attrs, "related_player")
        period = current_value(self, attrs, "period")
        clock_seconds = current_value(self, attrs, "clock_seconds")

        if event_type.sport_id != match.sport_id:
            raise serializers.ValidationError({"event_type": "Event type must belong to the match's sport."})
        check_team_in_match(match, team)

        if event_type.is_shootout:
            if not match.shootout_enabled:
                raise serializers.ValidationError({"event_type": "Shootouts are not enabled for this match."})
            if period is not None or clock_seconds is not None:
                raise serializers.ValidationError("Shootout kicks have no period or clock time.")
        elif period is None or clock_seconds is None:
            raise serializers.ValidationError("period and clock_seconds are required for this event.")
        elif period > match.period_count and not match.extra_time_enabled:
            raise serializers.ValidationError({"period": "Extra time is not enabled for this match."})

        day = match.scheduled_at.date()
        if player is not None and not has_stint(player, team, day):
            raise serializers.ValidationError({"player": "Player is not in this team's squad on the match date."})

        role = event_type.related_player_role
        if role == EventType.RelatedPlayerRole.NONE and related is not None:
            raise serializers.ValidationError({"related_player": "This event type takes no related player."})
        if related is not None:
            if related == player:
                raise serializers.ValidationError({"related_player": "Must be a different player."})
            if not has_stint(related, team, day):
                raise serializers.ValidationError(
                    {"related_player": "Player is not in this team's squad on the match date."}
                )
        return attrs


class MatchListSerializer(serializers.ModelSerializer):
    """Light shape for lists and live feeds: no lineups or events."""

    home_team_name = serializers.CharField(source="home_team.name", read_only=True)
    away_team_name = serializers.CharField(source="away_team.name", read_only=True)
    venue_name = serializers.CharField(source="venue.name", read_only=True)
    sport_name = serializers.CharField(source="sport.name", read_only=True)
    competition_name = serializers.CharField(source="competition.name", read_only=True, default=None)

    class Meta:
        model = Match
        fields = [
            "id", "sport", "sport_name", "competition", "competition_name", "stage", "group",
            "knockout_tie", "leg_number", "home_team", "home_team_name", "away_team",
            "away_team_name", "venue", "venue_name", "scheduled_at", "status",
            "started_at", "finished_at", "home_score", "away_score",
            "home_shootout_score", "away_shootout_score", "coverage_tier",
        ]

    SCORE_FIELDS = ("home_score", "away_score", "home_shootout_score", "away_shootout_score")

    def to_representation(self, instance):
        data = super().to_representation(instance)
        # RESULTS_ONLY matches show no score until the result is in
        # (API Contract v2: null scores until FINISHED).
        if (
            instance.coverage_tier == Match.CoverageTier.RESULTS_ONLY
            and instance.status != Match.Status.FINISHED
        ):
            for field in self.SCORE_FIELDS:
                data[field] = None
        return data


class MatchSerializer(MatchListSerializer):
    """
    Full match. Scores are read-only: they come from logged events. On create,
    rules-block fields left out of the request are copied from the competition,
    or from the sport for a friendly.
    """

    clock = MatchClockSerializer(read_only=True)
    reporters = MatchReporterSerializer(many=True, read_only=True)
    lineups = LineupEntrySerializer(many=True, read_only=True)
    events = MatchEventSerializer(many=True, read_only=True)

    class Meta(MatchListSerializer.Meta):
        fields = MatchListSerializer.Meta.fields + [
            f for f in RULES_FIELDS if f != "coverage_tier"
        ] + ["created_by", "clock", "reporters", "lineups", "events"]
        read_only_fields = [
            "started_at", "finished_at", "home_score", "away_score",
            "home_shootout_score", "away_shootout_score", "created_by",
        ]

    def validate(self, attrs):
        sport = current_value(self, attrs, "sport")
        competition = current_value(self, attrs, "competition")
        stage = current_value(self, attrs, "stage")
        group = current_value(self, attrs, "group")
        tie = current_value(self, attrs, "knockout_tie")
        leg = current_value(self, attrs, "leg_number")
        home = current_value(self, attrs, "home_team")
        away = current_value(self, attrs, "away_team")

        if home == away:
            raise serializers.ValidationError({"away_team": "A team cannot play itself."})
        for field, team in (("home_team", home), ("away_team", away)):
            if team.sport_id != sport.pk:
                raise serializers.ValidationError({field: "Team must play the match's sport."})

        if competition is not None:
            if competition.sport_id != sport.pk:
                raise serializers.ValidationError({"competition": "Competition must be for the match's sport."})
            registered = set(
                CompetitionTeam.objects.filter(
                    competition=competition, team__in=[home, away]
                ).values_list("team_id", flat=True)
            )
            if registered != {home.pk, away.pk}:
                raise serializers.ValidationError("Both teams must be registered in the competition.")
        elif stage is not None:
            raise serializers.ValidationError({"stage": "A friendly (no competition) cannot have a stage."})

        if stage is not None:
            if stage.competition_id != competition.pk:
                raise serializers.ValidationError({"stage": "Stage must belong to the match's competition."})
            if stage.stage_type == CompetitionStage.StageType.GROUP:
                if group is None or tie is not None or group.stage_id != stage.pk:
                    raise serializers.ValidationError({"group": "A GROUP-stage match needs a group from that stage."})
            else:
                if tie is None or group is not None or tie.stage_id != stage.pk:
                    raise serializers.ValidationError(
                        {"knockout_tie": "A KNOCKOUT-stage match needs a tie from that stage."}
                    )
            if leg is not None and not stage.two_legged:
                raise serializers.ValidationError({"leg_number": "Only two-legged ties have legs."})
        elif group is not None or tie is not None:
            raise serializers.ValidationError("Set the stage when setting a group or knockout tie.")
        return attrs

    def create(self, validated_data):
        source = validated_data.get("competition") or validated_data["sport"]
        # Check the raw request keys: with form data DRF fills a missing
        # boolean with False, which would hide that it was left out.
        for field, value in copy_rules(source).items():
            if field not in self.initial_data:
                validated_data[field] = value
        validated_data.update(
            status_timestamps(None, validated_data.get("status", Match.Status.SCHEDULED))
        )
        match = super().create(validated_data)
        ensure_clock(match.created_by, match)
        return match

    def update(self, instance, validated_data):
        new_status = validated_data.get("status", instance.status)
        if new_status != instance.status:
            validated_data.update(status_timestamps(instance, new_status))
        match = super().update(instance, validated_data)
        ensure_clock(self.context["request"].user, match)
        return match
