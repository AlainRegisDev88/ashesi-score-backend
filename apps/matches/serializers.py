
from rest_framework import serializers

from accounts.models import User
from competitions.models import CompetitionTeam, StageGroupTeam
from core.permissions import is_staff_of, is_super_admin
from sports.models import RULE_FIELDS, CoverageTier, EventType, Position
from sports.rules import effective, set_rule_errors
from teams.models import Player, Team
from teams.serializers import PlayerChipSerializer, TeamChipSerializer

from . import services
from .models import LineupEntry, Match, MatchEvent, Venue
from .participation import minutes, plus_minus


class VenueSerializer(serializers.ModelSerializer):
    class Meta:
        model = Venue
        fields = ["id", "name", "slug", "description", "capacity", "photo", "is_active"]


class VenueChipSerializer(serializers.ModelSerializer):
    class Meta:
        model = Venue
        fields = ["id", "name", "slug"]


# ------------------------------------------------------------------ read shapes

class MatchEventSerializer(serializers.ModelSerializer):
    event_type = serializers.SerializerMethodField()
    player = PlayerChipSerializer(read_only=True)
    related_player = PlayerChipSerializer(read_only=True)
    time_label = serializers.SerializerMethodField()

    class Meta:
        model = MatchEvent
        fields = ["id", "event_type", "team", "player", "related_player", "period",
                  "clock_seconds", "time_label", "is_voided", "created_at", "created_by",
                  "voided_at", "voided_by"]

    def get_event_type(self, obj) -> dict:
        et = obj.event_type
        return {"id": et.id, "code": et.code, "name": et.name, "points": et.points,
                "credits_opponent": et.credits_opponent, "is_shootout": et.is_shootout,
                "player_required": et.player_required, "related_player_role": et.related_player_role}

    def get_time_label(self, obj) -> str:
        return services.event_time_label(obj.match, obj.period, obj.clock_seconds)


class LineupEntrySerializer(serializers.ModelSerializer):
    player = PlayerChipSerializer(read_only=True)
    position = serializers.SerializerMethodField()

    class Meta:
        model = LineupEntry
        fields = ["id", "player", "position", "jersey_number", "is_starter"]

    def get_position(self, obj) -> dict | None:
        return {"id": obj.position.id, "code": obj.position.code, "name": obj.position.name} \
            if obj.position else None


def formation(starters):
    """Football shape from the starters' positions, e.g. "4-3-3" (None if positions are missing)."""
    rows = {"DF": 0, "MF": 0, "FW": 0}
    for e in starters:
        code = e.position.code if e.position else None
        if code == "GK":
            continue
        if code not in rows:
            return None
        rows[code] += 1
    return "-".join(str(n) for n in rows.values() if n) or None


def lineups_payload(match):
    entries = sorted(match.lineup_entries.all(), key=lambda e: (not e.is_starter, e.id))
    played = minutes(match) if entries else {}
    pm = plus_minus(match) if entries and match.sport.slug == "basketball" else {}
    out = {}
    for side, team_id in (("home", match.home_team_id), ("away", match.away_team_id)):
        rows = [e for e in entries if e.team_id == team_id]
        starters = [e for e in rows if e.is_starter]

        def dump(items):
            data = LineupEntrySerializer(items, many=True).data
            for row, e in zip(data, items, strict=True):
                p = played.get(e.player_id)
                row["minutes"] = None if p is None or p["seconds"] is None else p["seconds"] // 60
                row["sets_played"] = None if p is None else p["sets"]
                row["subbed_on"] = None if p is None else p["subbed_on"]
                row["subbed_off"] = None if p is None else p["subbed_off"]
                row["sent_off"] = bool(p and p["sent_off"])
                row["plus_minus"] = pm.get(e.player_id) if pm else None
            return data

        out[side] = {
            "formation": formation(starters) if match.sport.slug == "football" else None,
            "starters": dump(starters),
            "bench": dump([e for e in rows if not e.is_starter]),
        }
    return out


class MatchListSerializer(serializers.ModelSerializer):
    """Compact shape for live cards and fixture/result rows."""

    sport = serializers.SerializerMethodField()
    competition = serializers.SerializerMethodField()
    home_team = TeamChipSerializer(read_only=True)
    away_team = TeamChipSerializer(read_only=True)
    venue = VenueChipSerializer(read_only=True)
    score = serializers.SerializerMethodField()
    clock = serializers.SerializerMethodField()
    winner_team_id = serializers.IntegerField(source="winner_id", read_only=True)
    is_friendly = serializers.BooleanField(read_only=True)

    class Meta:
        model = Match
        fields = ["id", "sport", "competition", "is_friendly", "stage", "group", "knockout_tie",
                  "leg_number", "home_team", "away_team", "venue", "scheduled_at", "status",
                  "coverage_tier", "score", "winner_team_id", "clock", "started_at", "finished_at"]

    def get_sport(self, obj) -> dict:
        s = obj.sport
        return {"id": s.id, "name": s.name, "slug": s.slug, "scoring_mode": s.scoring_mode,
                "has_clock": s.has_clock, "clock_direction": s.clock_direction,
                "period_label": s.period_label}

    def get_competition(self, obj) -> dict | None:
        c = obj.competition
        return ({"id": c.id, "name": c.name, "competition_type": c.competition_type, "logo": c.logo}
                if c else None)

    def get_score(self, obj) -> dict | None:
        # RESULTS_ONLY: nothing is shown until the match is finished.
        if obj.coverage_tier == CoverageTier.RESULTS_ONLY and obj.status != Match.Status.FINISHED:
            return None
        if obj.status in (Match.Status.SCHEDULED, Match.Status.POSTPONED, Match.Status.CANCELLED):
            return None
        return {"home": obj.home_score, "away": obj.away_score,
                "home_shootout": obj.home_shootout_score, "away_shootout": obj.away_shootout_score,
                "unit": "sets" if obj.sport.uses_sets else "points",
                "periods": [{"period": p.period, "label": services.period_label(obj, p.period),
                             "home": p.home_points, "away": p.away_points,
                             "is_complete": p.is_complete, "winner": p.winner_side}
                            for p in obj.period_scores.all()]}

    def get_clock(self, obj) -> dict | None:
        if obj.coverage_tier != CoverageTier.FULL_LIVE or obj.status != Match.Status.LIVE:
            return None
        clock = getattr(obj, "clock", None)
        return services.clock_state(obj, clock) if clock else None


class MatchDetailSerializer(MatchListSerializer):
    """Match Detail: content depends on coverage_tier (UI Spec 2.10)."""

    rules = serializers.SerializerMethodField()
    stage_detail = serializers.SerializerMethodField()
    aggregate = serializers.SerializerMethodField()
    events = serializers.SerializerMethodField()
    lineups = serializers.SerializerMethodField()
    reporters = serializers.SerializerMethodField()

    class Meta(MatchListSerializer.Meta):
        fields = MatchListSerializer.Meta.fields + [
            "rules", "stage_detail", "aggregate", "events", "lineups", "reporters"]

    def get_rules(self, obj) -> dict:
        rules = obj.rules_dict()
        if obj.sport.uses_sets:
            rules["sets_to_win"] = obj.sets_to_win
        return rules

    def get_stage_detail(self, obj) -> dict | None:
        if not obj.stage_id:
            return None
        return {"stage": {"id": obj.stage.id, "name": obj.stage.name,
                          "stage_type": obj.stage.stage_type},
                "group": {"id": obj.group.id, "name": obj.group.name} if obj.group_id else None,
                "knockout_tie": obj.knockout_tie_id}

    def get_aggregate(self, obj) -> dict | None:
        """Aggregate score for the second leg of a two-legged tie."""
        if not (obj.knockout_tie_id and obj.leg_number == 2):
            return None
        totals = {obj.home_team_id: 0, obj.away_team_id: 0}
        for m in obj.knockout_tie.matches.exclude(status__in=["SCHEDULED", "POSTPONED", "CANCELLED"]):
            totals[m.home_team_id] = totals.get(m.home_team_id, 0) + m.home_score
            totals[m.away_team_id] = totals.get(m.away_team_id, 0) + m.away_score
        return {"home": totals[obj.home_team_id], "away": totals[obj.away_team_id]}

    def get_events(self, obj) -> list[dict] | None:
        if obj.coverage_tier != CoverageTier.FULL_LIVE:
            return None
        events = [e for e in obj.events.all() if not e.is_voided]
        return MatchEventSerializer(events, many=True).data

    def get_lineups(self, obj) -> dict | None:
        if obj.coverage_tier == CoverageTier.RESULTS_ONLY:
            return None
        return lineups_payload(obj)

    def get_reporters(self, obj) -> list[dict] | None:
        request = self.context.get("request")
        if not (request and is_staff_of(request.user, obj.sport_id)):
            return None
        return [{"id": r.user.id, "email": r.user.email, "first_name": r.user.first_name,
                 "last_name": r.user.last_name} for r in obj.reporters.all()]


# ------------------------------------------------------------------ write shapes

class MatchWriteSerializer(serializers.ModelSerializer):
    """Create / edit a match. Rules default from the competition (or sport, for friendlies)."""

    reporters = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(role=User.Role.REPORTER, is_active=True),
        many=True, required=False, write_only=True)

    class Meta:
        model = Match
        fields = ["id", "sport", "competition", "stage", "group", "knockout_tie", "leg_number",
                  "home_team", "away_team", "venue", "scheduled_at", "reporters", *RULE_FIELDS]
        extra_kwargs = {f: {"required": False} for f in RULE_FIELDS}

    def validate(self, attrs):
        inst = self.instance
        get = lambda f: attrs.get(f, getattr(inst, f, None))  # noqa: E731
        sport, comp = get("sport"), get("competition")
        home, away = get("home_team"), get("away_team")
        stage, group, tie, leg = get("stage"), get("group"), get("knockout_tie"), get("leg_number")
        user = self.context["request"].user
        errors = {}

        if inst is not None:
            if "sport" in attrs and attrs["sport"] != inst.sport:
                errors["sport"] = "A match's sport can't be changed."
            changing_rules = any(f in attrs and attrs[f] != getattr(inst, f) for f in RULE_FIELDS)
            started = inst.started_at is not None or inst.status == Match.Status.LIVE
            if changing_rules and not is_super_admin(user) and (
                    started or inst.status != Match.Status.SCHEDULED):
                errors["coverage_tier"] = "Rules can only be edited until kick-off."
            # Events and lineups belong to a team, so the teams are fixed once play starts. A Super
            # Admin can still correct a match that has a typed-in score and nothing else.
            if started and (not is_super_admin(user) or inst.events.exists()
                            or inst.lineup_entries.exists()):
                for f in ("home_team", "away_team"):
                    if f in attrs and attrs[f] != getattr(inst, f):
                        errors[f] = "The teams can't be changed once the match has started."
        if home == away:
            errors["away_team"] = "Home and away teams must differ."
        for f, team in (("home_team", home), ("away_team", away)):
            if team and team.sport_id != sport.id:
                errors[f] = "Team must play this match's sport."
        if comp:
            if comp.sport_id != sport.id:
                errors["competition"] = "Competition belongs to another sport."
            registered = set(CompetitionTeam.objects.filter(competition=comp)
                             .values_list("team_id", flat=True))
            for f, team in (("home_team", home), ("away_team", away)):
                if team and team.id not in registered:
                    errors[f] = "Team isn't registered in this competition."
        elif stage:
            errors["stage"] = "A friendly can't belong to a stage."
        if stage:
            if comp and stage.competition_id != comp.id:
                errors["stage"] = "Stage belongs to another competition."
            if stage.stage_type == "GROUP":
                if not group or group.stage_id != stage.id:
                    errors["group"] = "Pick a group of this stage."
                elif tie:
                    errors["knockout_tie"] = "Group-stage matches have no knockout tie."
                else:
                    in_group = set(StageGroupTeam.objects.filter(group=group)
                                   .values_list("team_id", flat=True))
                    if home.id not in in_group or away.id not in in_group:
                        errors["group"] = "Both teams must be in this group."
            else:
                if not tie or tie.stage_id != stage.id:
                    errors["knockout_tie"] = "Pick a tie of this stage."
                elif group:
                    errors["group"] = "Knockout matches have no group."
                elif tie.home_team_id and tie.away_team_id and \
                        {tie.home_team_id, tie.away_team_id} != {home.id, away.id}:
                    errors["knockout_tie"] = "Teams don't match this tie."
                if stage.two_legged and leg not in (1, 2):
                    errors["leg_number"] = "Two-legged ties need leg_number 1 or 2."
                if not stage.two_legged and leg is not None:
                    errors["leg_number"] = "Only two-legged ties have legs."
        elif group or tie or leg:
            errors["stage"] = "Set a stage when using group, knockout_tie or leg_number."
        venue = get("venue")
        if venue and not venue.is_active and (inst is None or "venue" in attrs):
            errors["venue"] = "Venue is not active."
        for reporter in attrs.get("reporters", []):
            if reporter.sport_id != sport.id:
                errors["reporters"] = f"{reporter.email} reports on another sport."
        if sport is not None:
            errors.update(set_rule_errors(sport.uses_sets, effective(attrs, inst, comp or sport),
                                          sport.name))
        extra = attrs.get("extra_time_enabled", getattr(inst, "extra_time_enabled", None))
        if extra and attrs.get("extra_time_period_length_seconds",
                               getattr(inst, "extra_time_period_length_seconds", None)) is None:
            source = comp or sport
            if source.extra_time_period_length_seconds is None:
                errors["extra_time_period_length_seconds"] = "Required when extra time is enabled."
        if errors:
            raise serializers.ValidationError(errors)
        return attrs

    def create(self, validated_data):
        reporters = validated_data.pop("reporters", [])
        source = validated_data.get("competition") or validated_data["sport"]
        for field in RULE_FIELDS:
            validated_data.setdefault(field, getattr(source, field))
        match = Match.objects.create(created_by=self.context["request"].user, **validated_data)
        self._assign(match, reporters)
        return match

    def update(self, instance, validated_data):
        reporters = validated_data.pop("reporters", None)
        match = super().update(instance, validated_data)
        # A lineup entered for a team that was swapped out no longer applies.
        match.lineup_entries.exclude(team__in=[match.home_team_id, match.away_team_id]).delete()
        if reporters is not None:
            match.reporters.exclude(user__in=reporters).delete()
            self._assign(match, reporters)
        return match

    def _assign(self, match, reporters):
        user = self.context["request"].user
        for r in reporters:
            match.reporters.get_or_create(user=r, defaults={"assigned_by": user})


class StatusSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=Match.Status.choices)
    scheduled_at = serializers.DateTimeField(required=False)


class PeriodScoreWriteSerializer(serializers.Serializer):
    home = serializers.IntegerField(min_value=0)
    away = serializers.IntegerField(min_value=0)


class ScoreSerializer(serializers.Serializer):
    """Typed-in score. Set-based sports send the sets won, or each set's points in
    period_scores (in order) and the sets won are worked out from them."""

    home_score = serializers.IntegerField(min_value=0, required=False)
    away_score = serializers.IntegerField(min_value=0, required=False)
    period_scores = PeriodScoreWriteSerializer(many=True, required=False)
    home_shootout_score = serializers.IntegerField(min_value=0, required=False, allow_null=True)
    away_shootout_score = serializers.IntegerField(min_value=0, required=False, allow_null=True)
    finish = serializers.BooleanField(default=False)


class MatchFormatSerializer(serializers.Serializer):
    """Sets to play / set targets (set-based sports) or periods and their length."""

    period_count = serializers.IntegerField(min_value=1, max_value=9, required=False)
    period_length_seconds = serializers.IntegerField(min_value=1, required=False)
    set_points_target = serializers.IntegerField(min_value=1, max_value=99, required=False)
    deciding_set_points_target = serializers.IntegerField(min_value=1, max_value=99, required=False,
                                                          allow_null=True)
    set_win_margin = serializers.IntegerField(min_value=1, max_value=10, required=False)

    def validate(self, attrs):
        if not attrs:
            raise serializers.ValidationError("Give at least one field to change.")
        return attrs


class ClockActionSerializer(serializers.Serializer):
    action = serializers.ChoiceField(choices=["start", "pause", "set", "added_time", "next_period"])
    seconds = serializers.IntegerField(min_value=0, required=False)


class LineupEntryWriteSerializer(serializers.Serializer):
    player = serializers.PrimaryKeyRelatedField(queryset=Player.objects.all())
    position = serializers.PrimaryKeyRelatedField(queryset=Position.objects.all(), required=False)
    jersey_number = serializers.IntegerField(min_value=0, max_value=99, required=False, allow_null=True)
    is_starter = serializers.BooleanField()


class LineupWriteSerializer(serializers.Serializer):
    team = serializers.PrimaryKeyRelatedField(queryset=Team.objects.all())
    entries = LineupEntryWriteSerializer(many=True)


class EventWriteSerializer(serializers.Serializer):
    event_type = serializers.PrimaryKeyRelatedField(queryset=EventType.objects.all())
    team = serializers.PrimaryKeyRelatedField(queryset=Team.objects.all())
    player = serializers.PrimaryKeyRelatedField(queryset=Player.objects.all(), required=False, allow_null=True)
    related_player = serializers.PrimaryKeyRelatedField(
        queryset=Player.objects.all(), required=False, allow_null=True)
    period = serializers.IntegerField(min_value=1, required=False)
    clock_seconds = serializers.IntegerField(min_value=0, required=False)


class ReporterAssignSerializer(serializers.Serializer):
    user = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.filter(role=User.Role.REPORTER, is_active=True))
