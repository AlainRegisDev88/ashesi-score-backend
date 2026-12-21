from django.db.models import Prefetch
from rest_framework import serializers, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from competitions.models import Competition
from core.mixins import SuperAdminWriteMixin
from matches.stats import player_stats
from sports.models import Sport

from .models import Manager, Player, SquadMembership, Team
from .serializers import ManagerSerializer, PlayerSerializer, SquadMembershipSerializer, TeamSerializer


class StatsFilter(serializers.Serializer):
    competition = serializers.PrimaryKeyRelatedField(queryset=Competition.objects.all(), required=False)
    team = serializers.PrimaryKeyRelatedField(queryset=Team.objects.all(), required=False)
    sport = serializers.PrimaryKeyRelatedField(queryset=Sport.objects.all(), required=False)


class TeamViewSet(SuperAdminWriteMixin, viewsets.ModelViewSet):
    queryset = Team.objects.select_related("sport")
    serializer_class = TeamSerializer
    filterset_fields = ["sport", "is_active"]
    lookup_field = "slug"


class ManagerViewSet(SuperAdminWriteMixin, viewsets.ModelViewSet):
    queryset = Manager.objects.select_related("team")
    serializer_class = ManagerSerializer
    filterset_fields = ["team", "is_active"]


class PlayerViewSet(SuperAdminWriteMixin, viewsets.ModelViewSet):
    queryset = Player.objects.prefetch_related(
        Prefetch(
            "squad_memberships",
            queryset=SquadMembership.objects.select_related("team", "position", "player"),
        )
    )
    serializer_class = PlayerSerializer
    filterset_fields = ["is_active"]
    lookup_field = "slug"

    @action(detail=True, methods=["get"])
    def stats(self, request, slug=None):
        """
        Derived player stats. Optional filters: ?competition=<id>, ?team=<id>,
        ?sport=<id>, ?friendlies=false (friendlies are included by default).
        """
        params = StatsFilter(data=request.query_params)
        params.is_valid(raise_exception=True)
        data = params.validated_data
        return Response(player_stats(
            self.get_object(),
            competition=data.get("competition"),
            team=data.get("team"),
            sport=data.get("sport"),
            include_friendlies=request.query_params.get("friendlies", "true").lower()
            not in ("false", "0", "no"),
        ))


class SquadMembershipViewSet(SuperAdminWriteMixin, viewsets.ModelViewSet):
    queryset = SquadMembership.objects.select_related("player", "team", "position")
    serializer_class = SquadMembershipSerializer
    filterset_fields = ["team", "player", "sport"]

    save_user_field = "created_by"
