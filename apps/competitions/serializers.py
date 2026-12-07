from rest_framework import serializers

from sports.models import RULE_FIELDS
from sports.rules import effective, set_rule_errors
from teams.serializers import TeamChipSerializer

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
        sport = attrs.get("sport", getattr(self.instance, "sport", None))
        comp = attrs.get("competition", getattr(self.instance, "competition", None))
        if (sport is None) == (comp is None):
            raise serializers.ValidationError("Set exactly one of sport (template) or competition.")
        return attrs


class CompetitionTeamSerializer(serializers.ModelSerializer):
    team_detail = TeamChipSerializer(source="team", read_only=True)

    class Meta:
        model = CompetitionTeam
        fields = ["id", "competition", "team", "team_detail"]

    def validate(self, attrs):
        if attrs["team"].sport_id != attrs["competition"].sport_id:
            raise serializers.ValidationError({"team": "Team must play the competition's sport."})
        return attrs


class StageGroupTeamSerializer(serializers.ModelSerializer):
    team_detail = TeamChipSerializer(source="team", read_only=True)

    class Meta:
        model = StageGroupTeam
        fields = ["id", "group", "team", "team_detail"]

    def validate(self, attrs):
        group = attrs.get("group", getattr(self.instance, "group", None))
        team = attrs.get("team", getattr(self.instance, "team", None))
        if group.stage.stage_type != CompetitionStage.StageType.GROUP:
            raise serializers.ValidationError({"group": "Group belongs to a knockout stage."})
        if not CompetitionTeam.objects.filter(competition=group.stage.competition, team=team).exists():
            raise serializers.ValidationError({"team": "Register the team in the competition first."})
        return attrs


class StageGroupSerializer(serializers.ModelSerializer):
    teams = StageGroupTeamSerializer(source="group_teams", many=True, read_only=True)

    class Meta:
        model = StageGroup
        fields = ["id", "stage", "name", "teams"]

    def validate_stage(self, stage):
        if stage.stage_type != CompetitionStage.StageType.GROUP:
            raise serializers.ValidationError("Groups can only be added to GROUP stages.")
        return stage


class KnockoutTieSerializer(serializers.ModelSerializer):
    home_team_detail = TeamChipSerializer(source="home_team", read_only=True)
    away_team_detail = TeamChipSerializer(source="away_team", read_only=True)
    winner_team_detail = TeamChipSerializer(source="winner_team", read_only=True)

    class Meta:
        model = KnockoutTie
        fields = ["id", "stage", "slot", "home_team", "home_team_detail", "away_team",
                  "away_team_detail", "winner_team", "winner_team_detail", "advances_to_tie",
                  "advances_to_slot"]

    def validate(self, attrs):
        get = lambda f: attrs.get(f, getattr(self.instance, f, None))  # noqa: E731
        stage = get("stage")
        if stage.stage_type != CompetitionStage.StageType.KNOCKOUT:
            raise serializers.ValidationError({"stage": "Ties can only be added to KNOCKOUT stages."})
        comp = stage.competition
        registered = set(comp.competition_teams.values_list("team_id", flat=True))
        for f in ("home_team", "away_team"):
            team = get(f)
            if team and team.id not in registered:
                raise serializers.ValidationError({f: "Register the team in the competition first."})
        winner = get("winner_team")
        if winner and winner not in (get("home_team"), get("away_team")):
            raise serializers.ValidationError({"winner_team": "Winner must be one of the two teams."})
        nxt = get("advances_to_tie")
        if nxt:
            if nxt.stage.competition_id != comp.id or nxt.stage.sequence <= stage.sequence:
                raise serializers.ValidationError(
                    {"advances_to_tie": "Must be a tie in a later stage of the same competition."})
            if not get("advances_to_slot"):
                raise serializers.ValidationError({"advances_to_slot": "Required with advances_to_tie."})
        return attrs


class CompetitionStageSerializer(serializers.ModelSerializer):
    groups = StageGroupSerializer(many=True, read_only=True)
    knockout_ties = KnockoutTieSerializer(many=True, read_only=True)

    class Meta:
        model = CompetitionStage
        fields = ["id", "competition", "name", "stage_type", "sequence", "two_legged",
                  "groups", "knockout_ties"]

    def validate(self, attrs):
        stage_type = attrs.get("stage_type", getattr(self.instance, "stage_type", None))
        two_legged = attrs.get("two_legged", getattr(self.instance, "two_legged", False))
        if two_legged and stage_type != CompetitionStage.StageType.KNOCKOUT:
            raise serializers.ValidationError({"two_legged": "Only knockout stages can be two-legged."})
        return attrs


class CompetitionSerializer(serializers.ModelSerializer):
    sport_slug = serializers.CharField(source="sport.slug", read_only=True)

    class Meta:
        model = Competition
        fields = ["id", "sport", "sport_slug", "name", "competition_type", "description", "logo",
                  "start_date", "end_date", "status", "points_for_win", "points_for_draw",
                  "points_for_narrow_win", "points_for_narrow_loss", *RULE_FIELDS]
        extra_kwargs = {f: {"required": False} for f in [*RULE_FIELDS, "points_for_win"]}

    def validate(self, attrs):
        start = attrs.get("start_date", getattr(self.instance, "start_date", None))
        end = attrs.get("end_date", getattr(self.instance, "end_date", None))
        if start and end and end < start:
            raise serializers.ValidationError({"end_date": "Must not be before start_date."})
        if self.instance and "sport" in attrs and attrs["sport"] != self.instance.sport:
            raise serializers.ValidationError({"sport": "A competition's sport can't be changed."})
        sport = attrs.get("sport") or getattr(self.instance, "sport", None)
        if sport is not None:
            get = effective(attrs, self.instance, sport)
            errors = set_rule_errors(sport.uses_sets, get, sport.name)
            if sport.uses_sets and attrs.get("points_for_draw") is not None:
                errors["points_for_draw"] = "Set-based sports have no draws; leave this empty."
            if not sport.uses_sets:
                for f in ("points_for_narrow_win", "points_for_narrow_loss"):
                    if attrs.get(f) is not None:
                        errors[f] = "Only set-based sports use narrow win/loss points."
            if errors:
                raise serializers.ValidationError(errors)
        return attrs

    def create(self, validated_data):
        sport = validated_data["sport"]
        # Defaults copied from the sport (v2.0 2.1) unless the request sets them.
        for field in RULE_FIELDS:
            validated_data.setdefault(field, getattr(sport, field))
        validated_data.setdefault("points_for_win", sport.points_for_win)
        for field in ("points_for_draw", "points_for_narrow_win", "points_for_narrow_loss"):
            if field not in self.initial_data:
                validated_data[field] = getattr(sport, field)
        competition = super().create(validated_data)
        RankingRule.objects.bulk_create([
            RankingRule(competition=competition, priority=r.priority, criterion=r.criterion)
            for r in RankingRule.objects.filter(sport=sport)
        ])
        return competition


class CompetitionDetailSerializer(CompetitionSerializer):
    teams = CompetitionTeamSerializer(source="competition_teams", many=True, read_only=True)
    ranking_rules = RankingRuleSerializer(many=True, read_only=True)
    stages = CompetitionStageSerializer(many=True, read_only=True)

    class Meta(CompetitionSerializer.Meta):
        fields = CompetitionSerializer.Meta.fields + ["teams", "ranking_rules", "stages"]


class RankingRulesReplaceSerializer(serializers.Serializer):
    criteria = serializers.ListField(
        child=serializers.ChoiceField(choices=RankingRule.Criterion.choices), allow_empty=False)

    def validate_criteria(self, value):
        if len(set(value)) != len(value):
            raise serializers.ValidationError("Each criterion may appear once.")
        return value
