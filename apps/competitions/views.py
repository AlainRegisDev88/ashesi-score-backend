from django.db import transaction
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from core.audit import AuditedViewSetMixin, log_action
from core.filters import SportParamMixin, int_param
from core.models import AuditLog
from core.permissions import ReadOnlyOrSportStaff, SportScopedWriteMixin, is_super_admin
from teams.leaders import leaders
from teams.stats import top_scorers

from .models import (
    Competition,
    CompetitionStage,
    CompetitionTeam,
    KnockoutTie,
    RankingRule,
    StageGroup,
    StageGroupTeam,
)
from .serializers import (
    CompetitionDetailSerializer,
    CompetitionSerializer,
    CompetitionStageSerializer,
    CompetitionTeamSerializer,
    KnockoutTieSerializer,
    RankingRuleSerializer,
    RankingRulesReplaceSerializer,
    StageGroupSerializer,
    StageGroupTeamSerializer,
)
from .standings import competition_standings


class ScopedViewSet(SportScopedWriteMixin, AuditedViewSetMixin, viewsets.ModelViewSet):
    permission_classes = [ReadOnlyOrSportStaff]


class CompetitionViewSet(SportParamMixin, ScopedViewSet):
    queryset = Competition.objects.select_related("sport")
    filterset_fields = ["competition_type", "status"]
    search_fields = ["name"]

    def get_queryset(self):
        qs = self.filter_by_sport(super().get_queryset())
        if self.action == "retrieve":
            qs = qs.prefetch_related("competition_teams__team", "ranking_rules",
                                     "stages__groups__group_teams__team",
                                     "stages__knockout_ties")
        return qs

    def get_serializer_class(self):
        return CompetitionDetailSerializer if self.action == "retrieve" else CompetitionSerializer

    def sport_id_for(self, data, instance=None):
        return data["sport"].id if "sport" in data else instance.sport_id

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get"])
    def standings(self, request, pk=None):
        return Response(competition_standings(self.get_object()))

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get"], url_path="top-scorers")
    def top_scorers(self, request, pk=None):
        comp = self.get_object()
        limit = int_param(request.query_params, "limit", 20, maximum=100)
        return Response(top_scorers(competition_id=comp.id, limit=limit))

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get"])
    def leaders(self, request, pk=None):
        comp = self.get_object()
        p = request.query_params
        return Response(leaders(comp.sport, competition_id=comp.id, category=p.get("category"),
                                limit=int_param(p, "limit", 10, maximum=100)))

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get"])
    def bracket(self, request, pk=None):
        """Knockout stages as columns of ties, each with its legs and aggregate (UI Spec 2.7)."""
        comp = self.get_object()
        stages = (comp.stages.filter(stage_type=CompetitionStage.StageType.KNOCKOUT)
                  .prefetch_related("knockout_ties__home_team", "knockout_ties__away_team",
                                    "knockout_ties__winner_team", "knockout_ties__matches"))
        chip = lambda t: {"id": t.id, "name": t.name, "short_name": t.short_name,  # noqa: E731
                          "slug": t.slug, "logo": t.logo} if t else None
        out = []
        for stage in stages:
            ties = []
            for tie in stage.knockout_ties.all():
                legs = sorted(tie.matches.all(), key=lambda m: (m.leg_number or 0, m.scheduled_at))
                aggregate = None
                if tie.home_team_id and tie.away_team_id and legs:
                    aggregate = {"home": 0, "away": 0}
                    for m in legs:
                        if m.status in ("LIVE", "FINISHED"):
                            for team_id, goals in ((m.home_team_id, m.home_score),
                                                   (m.away_team_id, m.away_score)):
                                side = "home" if team_id == tie.home_team_id else "away"
                                aggregate[side] += goals
                ties.append({
                    "id": tie.id, "slot": tie.slot,
                    "home_team": chip(tie.home_team), "away_team": chip(tie.away_team),
                    "winner_team": chip(tie.winner_team),
                    "advances_to_tie": tie.advances_to_tie_id, "advances_to_slot": tie.advances_to_slot,
                    "aggregate": aggregate,
                    "legs": [{"match": m.id, "leg_number": m.leg_number, "status": m.status,
                              "scheduled_at": m.scheduled_at, "home_team": m.home_team_id,
                              "away_team": m.away_team_id,
                              "home_score": m.home_score if m.status in ("LIVE", "FINISHED") else None,
                              "away_score": m.away_score if m.status in ("LIVE", "FINISHED") else None,
                              "home_shootout_score": m.home_shootout_score,
                              "away_shootout_score": m.away_shootout_score} for m in legs],
                })
            out.append({"id": stage.id, "name": stage.name, "sequence": stage.sequence,
                        "two_legged": stage.two_legged, "ties": ties})
        return Response({"competition": comp.id, "stages": out})

    @extend_schema(request=RankingRulesReplaceSerializer, responses=RankingRuleSerializer(many=True))
    @action(detail=True, methods=["put"], url_path="ranking-rules")
    def replace_ranking_rules(self, request, pk=None):
        """Replace the competition's ordered tie-break list in one call."""
        comp = self.get_object()
        self.check_sport_scope(comp.sport_id)
        s = RankingRulesReplaceSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        with transaction.atomic():
            before = list(comp.ranking_rules.values_list("criterion", flat=True))
            comp.ranking_rules.all().delete()
            RankingRule.objects.bulk_create([
                RankingRule(competition=comp, priority=i, criterion=c)
                for i, c in enumerate(s.validated_data["criteria"], start=1)])
            log_action(request.user, AuditLog.Action.UPDATE, comp,
                       before={"ranking_rules": before},
                       after={"ranking_rules": s.validated_data["criteria"]})
        return Response(RankingRuleSerializer(comp.ranking_rules.all(), many=True).data)


class CompetitionTeamViewSet(ScopedViewSet):
    queryset = CompetitionTeam.objects.select_related("team", "competition")
    serializer_class = CompetitionTeamSerializer
    filterset_fields = ["competition", "team"]
    http_method_names = ["get", "post", "delete", "head", "options"]

    def sport_id_for(self, data, instance=None):
        return data["competition"].sport_id if "competition" in data else instance.competition.sport_id


class RankingRuleViewSet(ScopedViewSet):
    """Template rows (sport set) are Super Admin only; competition rows follow the sport scope."""

    queryset = RankingRule.objects.all()
    serializer_class = RankingRuleSerializer
    filterset_fields = ["sport", "competition"]

    def sport_id_for(self, data, instance=None):
        sport = data.get("sport", getattr(instance, "sport", None))
        comp = data.get("competition", getattr(instance, "competition", None))
        if sport is not None:
            if not is_super_admin(self.request.user):
                raise PermissionDenied("Only a Super Admin edits sport templates.")
            return sport.id
        return comp.sport_id


class CompetitionStageViewSet(ScopedViewSet):
    queryset = CompetitionStage.objects.prefetch_related("groups__group_teams__team", "knockout_ties")
    serializer_class = CompetitionStageSerializer
    filterset_fields = ["competition", "stage_type"]

    def sport_id_for(self, data, instance=None):
        return data["competition"].sport_id if "competition" in data else instance.competition.sport_id


class StageGroupViewSet(ScopedViewSet):
    queryset = StageGroup.objects.select_related("stage__competition").prefetch_related("group_teams__team")
    serializer_class = StageGroupSerializer
    filterset_fields = ["stage"]

    def sport_id_for(self, data, instance=None):
        stage = data.get("stage") or instance.stage
        return stage.competition.sport_id


class StageGroupTeamViewSet(ScopedViewSet):
    queryset = StageGroupTeam.objects.select_related("team", "group__stage__competition")
    serializer_class = StageGroupTeamSerializer
    filterset_fields = ["group", "team"]
    http_method_names = ["get", "post", "delete", "head", "options"]

    def sport_id_for(self, data, instance=None):
        group = data.get("group") or instance.group
        return group.stage.competition.sport_id


class KnockoutTieViewSet(ScopedViewSet):
    queryset = KnockoutTie.objects.select_related("stage__competition", "home_team", "away_team",
                                                  "winner_team")
    serializer_class = KnockoutTieSerializer
    filterset_fields = ["stage"]

    def sport_id_for(self, data, instance=None):
        stage = data.get("stage") or instance.stage
        return stage.competition.sport_id
