from django.db import transaction
from rest_framework import serializers

from core.serializers import current_value
from sports.models import RULES_FIELDS, copy_rules

from .models import (
    Competition,
    CompetitionStage,
    CompetitionTeam,
    KnockoutTie,
    RankingRule,
    StageGroup,
    StageGroupTeam,
)


class RankingRuleSerializer(serializers.ModelSerializer):
    class Meta:
        model = RankingRule
        fields = ["id", "sport", "competition", "priority", "criterion"]

    def validate(self, attrs):
        sport = current_value(self, attrs, "sport")
        competition = current_value(self, attrs, "competition")
        if (sport is None) == (competition is None):
            raise serializers.ValidationError(
                "Set exactly one of sport (a template rule) or competition."
            )
        return attrs


class CompetitionTeamSerializer(serializers.ModelSerializer):
    team_name = serializers.CharField(source="team.name", read_only=True)

    class Meta:
        model = CompetitionTeam
        fields = ["id", "competition", "team", "team_name", "created_at"]
        read_only_fields = ["created_at"]

    def validate(self, attrs):
        competition = current_value(self, attrs, "competition")
        team = current_value(self, attrs, "team")
        if team.sport_id != competition.sport_id:
            raise serializers.ValidationError({"team": "Team must play the competition's sport."})
        return attrs


class StageGroupTeamSerializer(serializers.ModelSerializer):
    team_name = serializers.CharField(source="team.name", read_only=True)

    class Meta:
        model = StageGroupTeam
        fields = ["id", "group", "team", "team_name"]

    def validate(self, attrs):
        group = current_value(self, attrs, "group")
        team = current_value(self, attrs, "team")
        competition_id = group.stage.competition_id
        if not CompetitionTeam.objects.filter(competition_id=competition_id, team=team).exists():
            raise serializers.ValidationError(
                {"team": "Register the team in the competition before adding it to a group."}
            )
        return attrs


class StageGroupSerializer(serializers.ModelSerializer):
    group_teams = StageGroupTeamSerializer(many=True, read_only=True)

    class Meta:
        model = StageGroup
        fields = ["id", "stage", "name", "group_teams"]

    def validate_stage(self, stage):
        if stage.stage_type != CompetitionStage.StageType.GROUP:
            raise serializers.ValidationError("Groups can only be added to a GROUP stage.")
        return stage


class KnockoutTieSerializer(serializers.ModelSerializer):
    home_team_name = serializers.CharField(source="home_team.name", read_only=True, default=None)
    away_team_name = serializers.CharField(source="away_team.name", read_only=True, default=None)
    winner_team_name = serializers.CharField(source="winner_team.name", read_only=True, default=None)

    class Meta:
        model = KnockoutTie
        fields = [
            "id", "stage", "slot", "home_team", "home_team_name",
            "away_team", "away_team_name", "winner_team", "winner_team_name",
            "advances_to_tie", "advances_to_slot",
        ]

    def validate(self, attrs):
        stage = current_value(self, attrs, "stage")
        if stage.stage_type != CompetitionStage.StageType.KNOCKOUT:
            raise serializers.ValidationError({"stage": "Ties can only be added to a KNOCKOUT stage."})
        if current_value(self, attrs, "advances_to_tie") and not current_value(self, attrs, "advances_to_slot"):
            raise serializers.ValidationError(
                {"advances_to_slot": "Say which side (HOME/AWAY) of the next tie the winner fills."}
            )
        winner = current_value(self, attrs, "winner_team")
        sides = {current_value(self, attrs, "home_team"), current_value(self, attrs, "away_team")}
        if winner is not None and winner not in sides:
            raise serializers.ValidationError({"winner_team": "The winner must be one of the two teams."})
        return attrs


class CompetitionStageSerializer(serializers.ModelSerializer):
    groups = StageGroupSerializer(many=True, read_only=True)
    knockout_ties = KnockoutTieSerializer(many=True, read_only=True)

    class Meta:
        model = CompetitionStage
        fields = [
            "id", "competition", "name", "stage_type", "sequence", "two_legged",
            "groups", "knockout_ties",
        ]

    def validate(self, attrs):
        if current_value(self, attrs, "two_legged") and (
            current_value(self, attrs, "stage_type") != CompetitionStage.StageType.KNOCKOUT
        ):
            raise serializers.ValidationError({"two_legged": "Only KNOCKOUT stages can be two-legged."})
        return attrs


class CompetitionSerializer(serializers.ModelSerializer):
    """
    On create, points and rules-block fields left out of the request are copied
    from the sport, and the sport's ranking-rule template is copied in.
    """

    ranking_rules = RankingRuleSerializer(many=True, read_only=True)
    competition_teams = CompetitionTeamSerializer(many=True, read_only=True)
    stages = CompetitionStageSerializer(many=True, read_only=True)
    sport_name = serializers.CharField(source="sport.name", read_only=True)

    class Meta:
        model = Competition
        fields = [
            "id", "name", "sport", "sport_name", "competition_type", "status",
            "start_date", "end_date", "points_for_win", "points_for_draw", *RULES_FIELDS,
            "ranking_rules", "competition_teams", "stages",
        ]

    def validate(self, attrs):
        start = current_value(self, attrs, "start_date")
        end = current_value(self, attrs, "end_date")
        if start and end and end < start:
            raise serializers.ValidationError({"end_date": "End date cannot be before the start date."})
        return attrs

    @transaction.atomic
    def create(self, validated_data):
        sport = validated_data["sport"]
        defaults = copy_rules(sport)
        defaults["points_for_win"] = sport.points_for_win
        defaults["points_for_draw"] = sport.points_for_draw
        # Check the raw request keys: with form data DRF fills a missing
        # boolean with False, which would hide that it was left out.
        for field, value in defaults.items():
            if field not in self.initial_data:
                validated_data[field] = value
        competition = super().create(validated_data)
        RankingRule.objects.bulk_create(
            RankingRule(competition=competition, priority=rule.priority, criterion=rule.criterion)
            for rule in sport.ranking_rules.all()
        )
        return competition
