from django.db import transaction
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied
from rest_framework.response import Response

from core.audit import AuditedViewSetMixin, log_action
from core.filters import SportParamMixin
from core.models import AuditLog
from core.permissions import ReadOnlyOrSportStaff, SportScopedWriteMixin, is_super_admin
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

    @action(detail=True, methods=["get"])
    def standings(self, request, pk=None):
        return Response(competition_standings(self.get_object()))

    @action(detail=True, methods=["get"], url_path="top-scorers")
    def top_scorers(self, request, pk=None):
        comp = self.get_object()
        limit = min(int(request.query_params.get("limit", 20)), 100)
        return Response(top_scorers(competition_id=comp.id, limit=limit))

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
