from django.db.models import Prefetch
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core.mixins import ScopedWriteMixin
from matches.models import Match
from matches.stats import top_scorers
from core.permissions import is_sport_admin, is_super_admin, require

from .models import (
    Competition,
    CompetitionStage,
    CompetitionTeam,
    KnockoutTie,
    RankingRule,
    StageGroup,
    StageGroupTeam,
)
from .standings import standings
from .serializers import (
    CompetitionSerializer,
    CompetitionStageSerializer,
    CompetitionTeamSerializer,
    KnockoutTieSerializer,
    RankingRuleSerializer,
    StageGroupSerializer,
    StageGroupTeamSerializer,
)

_TIES = KnockoutTie.objects.select_related("home_team", "away_team", "winner_team")
_GROUPS = StageGroup.objects.prefetch_related(
    Prefetch("group_teams", queryset=StageGroupTeam.objects.select_related("team"))
)
_STAGES = CompetitionStage.objects.prefetch_related(
    Prefetch("groups", queryset=_GROUPS), Prefetch("knockout_ties", queryset=_TIES)
)


class CompetitionScopedMixin(ScopedWriteMixin):
    """Writes allowed for a Super Admin or the Admin of the competition's sport."""

    def competition_of(self, incoming):
        raise NotImplementedError

    def authorize(self, incoming, action):
        for version in self.versions(incoming):
            competition = self.competition_of(version)
            require(
                competition is not None and is_sport_admin(self.user, competition.sport_id),
                "Only the Admin of this competition's sport can change it.",
            )


class CompetitionViewSet(ScopedWriteMixin, viewsets.ModelViewSet):
    queryset = Competition.objects.select_related("sport").prefetch_related(
        "ranking_rules",
        Prefetch("competition_teams", queryset=CompetitionTeam.objects.select_related("team")),
        Prefetch("stages", queryset=_STAGES),
    )
    serializer_class = CompetitionSerializer
    filterset_fields = ["sport", "competition_type", "status"]

    def authorize(self, incoming, action):
        for version in self.versions(incoming):
            require(
                is_sport_admin(self.user, version.sport),
                "Only the Admin of this sport can manage its competitions.",
            )

    @action(detail=True, methods=["get"])
    def standings(self, request, pk=None):
        """
        The league table (competitions without stages, or the matches played
        outside any stage) and one table per group of every GROUP stage.
        """
        competition = self.get_object()
        finished = Match.objects.filter(competition=competition, status=Match.Status.FINISHED)
        has_stages = competition.stages.exists()
        league_matches = finished.filter(stage__isnull=True)
        table = None
        if not has_stages or league_matches.exists():
            teams = [ct.team for ct in competition.competition_teams.all()]
            table = standings(competition, teams, league_matches)
        groups = []
        for stage in competition.stages.all():
            for group in stage.groups.all():
                teams = [gt.team for gt in group.group_teams.all()]
                groups.append({
                    "stage": stage.pk, "stage_name": stage.name, "group": group.pk,
                    "group_name": group.name,
                    "table": standings(competition, teams, finished.filter(group=group)),
                })
        return Response({"competition": competition.pk, "table": table, "groups": groups})

    @action(detail=True, methods=["get"], url_path="top-scorers", url_name="top-scorers")
    def top_scorers_view(self, request, pk=None):
        try:
            limit = min(max(int(request.query_params.get("limit", 20)), 1), 100)
        except ValueError:
            limit = 20
        return Response(top_scorers(self.get_object(), limit=limit))


class CompetitionTeamViewSet(CompetitionScopedMixin, viewsets.ModelViewSet):
    queryset = CompetitionTeam.objects.select_related("team", "competition")
    serializer_class = CompetitionTeamSerializer
    filterset_fields = ["competition", "team"]

    def competition_of(self, incoming):
        return incoming.competition


class RankingRuleViewSet(ScopedWriteMixin, viewsets.ModelViewSet):
    queryset = RankingRule.objects.select_related("competition")
    serializer_class = RankingRuleSerializer
    filterset_fields = ["competition", "sport"]

    def authorize(self, incoming, action):
        for version in self.versions(incoming):
            if version.competition is None:
                require(is_super_admin(self.user), "Only a Super Admin can change sport templates.")
            else:
                require(
                    is_sport_admin(self.user, version.competition.sport_id),
                    "Only the Admin of this competition's sport can change its ranking rules.",
                )


class CompetitionStageViewSet(CompetitionScopedMixin, viewsets.ModelViewSet):
    queryset = _STAGES
    serializer_class = CompetitionStageSerializer
    filterset_fields = ["competition", "stage_type"]

    def competition_of(self, incoming):
        return incoming.competition


class StageGroupViewSet(CompetitionScopedMixin, viewsets.ModelViewSet):
    queryset = _GROUPS
    serializer_class = StageGroupSerializer
    filterset_fields = ["stage"]

    @action(detail=True, methods=["get"])
    def standings(self, request, pk=None):
        group = self.get_object()
        competition = group.stage.competition
        matches = Match.objects.filter(group=group, status=Match.Status.FINISHED)
        teams = [gt.team for gt in group.group_teams.all()]
        return Response({"group": group.pk, "table": standings(competition, teams, matches)})

    def competition_of(self, incoming):
        return incoming.stage.competition if incoming.stage else None


class StageGroupTeamViewSet(CompetitionScopedMixin, viewsets.ModelViewSet):
    queryset = StageGroupTeam.objects.select_related("team", "group__stage")
    serializer_class = StageGroupTeamSerializer
    filterset_fields = ["group", "team"]

    def competition_of(self, incoming):
        return incoming.group.stage.competition if incoming.group else None


class KnockoutTieViewSet(CompetitionScopedMixin, viewsets.ModelViewSet):
    queryset = _TIES
    serializer_class = KnockoutTieSerializer
    filterset_fields = ["stage"]

    def competition_of(self, incoming):
        return incoming.stage.competition if incoming.stage else None
