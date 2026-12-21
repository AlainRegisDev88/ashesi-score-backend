from django.db.models import Prefetch
from rest_framework import viewsets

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


class CompetitionViewSet(viewsets.ModelViewSet):
    queryset = Competition.objects.select_related("sport").prefetch_related(
        "ranking_rules",
        Prefetch("competition_teams", queryset=CompetitionTeam.objects.select_related("team")),
        Prefetch("stages", queryset=_STAGES),
    )
    serializer_class = CompetitionSerializer
    filterset_fields = ["sport", "competition_type", "status"]


class CompetitionTeamViewSet(viewsets.ModelViewSet):
    queryset = CompetitionTeam.objects.select_related("team", "competition")
    serializer_class = CompetitionTeamSerializer
    filterset_fields = ["competition", "team"]


class RankingRuleViewSet(viewsets.ModelViewSet):
    queryset = RankingRule.objects.all()
    serializer_class = RankingRuleSerializer
    filterset_fields = ["competition", "sport"]


class CompetitionStageViewSet(viewsets.ModelViewSet):
    queryset = _STAGES
    serializer_class = CompetitionStageSerializer
    filterset_fields = ["competition", "stage_type"]


class StageGroupViewSet(viewsets.ModelViewSet):
    queryset = _GROUPS
    serializer_class = StageGroupSerializer
    filterset_fields = ["stage"]


class StageGroupTeamViewSet(viewsets.ModelViewSet):
    queryset = StageGroupTeam.objects.select_related("team", "group__stage")
    serializer_class = StageGroupTeamSerializer
    filterset_fields = ["group", "team"]


class KnockoutTieViewSet(viewsets.ModelViewSet):
    queryset = _TIES
    serializer_class = KnockoutTieSerializer
    filterset_fields = ["stage"]
