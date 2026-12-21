from django.db.models import Prefetch
from rest_framework import viewsets

from .models import Manager, Player, SquadMembership, Team
from .serializers import ManagerSerializer, PlayerSerializer, SquadMembershipSerializer, TeamSerializer


class TeamViewSet(viewsets.ModelViewSet):
    queryset = Team.objects.select_related("sport")
    serializer_class = TeamSerializer
    filterset_fields = ["sport", "is_active"]
    lookup_field = "slug"


class ManagerViewSet(viewsets.ModelViewSet):
    queryset = Manager.objects.select_related("team")
    serializer_class = ManagerSerializer
    filterset_fields = ["team", "is_active"]


class PlayerViewSet(viewsets.ModelViewSet):
    queryset = Player.objects.prefetch_related(
        Prefetch(
            "squad_memberships",
            queryset=SquadMembership.objects.select_related("team", "position", "player"),
        )
    )
    serializer_class = PlayerSerializer
    filterset_fields = ["is_active"]
    lookup_field = "slug"


class SquadMembershipViewSet(viewsets.ModelViewSet):
    queryset = SquadMembership.objects.select_related("player", "team", "position")
    serializer_class = SquadMembershipSerializer
    filterset_fields = ["team", "player", "sport"]

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)
