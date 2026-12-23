from django.db import transaction
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core.audit import AuditedViewSetMixin, log_action, snapshot
from core.filters import SportParamMixin, int_param
from core.models import AuditLog
from core.permissions import ReadOnlyOrSuperAdmin

from . import stats
from .models import Manager, Player, SquadMembership, Team
from .serializers import (
    ManagerSerializer,
    PlayerSerializer,
    ReleaseSerializer,
    SquadMembershipSerializer,
    TeamSerializer,
    TransferSerializer,
)


class TeamViewSet(SportParamMixin, AuditedViewSetMixin, viewsets.ModelViewSet):
    queryset = Team.objects.select_related("sport", "manager")
    serializer_class = TeamSerializer
    permission_classes = [ReadOnlyOrSuperAdmin]
    lookup_field = "slug"
    filterset_fields = ["is_active"]
    search_fields = ["name", "short_name"]

    def get_queryset(self):
        return self.filter_by_sport(super().get_queryset())

    @extend_schema(responses=SquadMembershipSerializer(many=True))
    @action(detail=True, methods=["get"])
    def squad(self, request, slug=None):
        team = self.get_object()
        rows = (SquadMembership.objects.filter(team=team, end_date__isnull=True)
                .select_related("player", "position", "team").order_by("position_id", "jersey_number"))
        return Response(SquadMembershipSerializer(rows, many=True).data)

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get"])
    def stats(self, request, slug=None):
        team = self.get_object()
        return Response(stats.team_stats(team, competition_id=int_param(request.query_params, "competition")))


class ManagerViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    queryset = Manager.objects.select_related("team")
    serializer_class = ManagerSerializer
    permission_classes = [ReadOnlyOrSuperAdmin]
    filterset_fields = ["team", "is_active"]
    search_fields = ["first_name", "last_name"]


class PlayerViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    queryset = Player.objects.prefetch_related("squad_memberships__team",
                                               "squad_memberships__position")
    serializer_class = PlayerSerializer
    permission_classes = [ReadOnlyOrSuperAdmin]
    lookup_field = "slug"
    filterset_fields = ["is_active"]
    search_fields = ["first_name", "last_name"]

    def get_queryset(self):
        qs = super().get_queryset()
        params = self.request.query_params
        current = {"squad_memberships__end_date__isnull": True}
        if params.get("team"):
            key = "squad_memberships__team_id" if params["team"].isdecimal() else "squad_memberships__team__slug"
            qs = qs.filter(**current, **{key: params["team"]})
        if params.get("sport"):
            key = "squad_memberships__sport_id" if params["sport"].isdecimal() else "squad_memberships__sport__slug"
            qs = qs.filter(**current, **{key: params["sport"]})
        if params.get("position"):
            qs = qs.filter(**current, squad_memberships__position__code=params["position"])
        return qs.distinct()

    @extend_schema(responses=SquadMembershipSerializer(many=True))
    @action(detail=True, methods=["get"])
    def career(self, request, slug=None):
        player = self.get_object()
        rows = player.squad_memberships.select_related("team", "position").order_by("-start_date")
        return Response(SquadMembershipSerializer(rows, many=True).data)

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get"])
    def stats(self, request, slug=None):
        player = self.get_object()
        p = request.query_params
        return Response(stats.player_stats(
            player,
            competition_id=int_param(p, "competition"),
            team_id=int_param(p, "team"),
            include_friendlies=p.get("include_friendlies", "true").lower() != "false",
        ))

    @extend_schema(request=TransferSerializer, responses=SquadMembershipSerializer)
    @action(detail=True, methods=["post"])
    def transfer(self, request, slug=None):
        player = self.get_object()
        s = TransferSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        d = s.validated_data
        team = d["team"]
        with transaction.atomic():
            current = (SquadMembership.objects.select_for_update()
                       .filter(player=player, sport_id=team.sport_id, end_date__isnull=True).first())
            if current:
                if current.team_id == team.id:
                    raise serializers.ValidationError({"team": "Player is already in this team."})
                if d["start_date"] <= current.start_date:
                    raise serializers.ValidationError(
                        {"start_date": "Must be after the current stint started "
                                       f"({current.start_date})."})
                before = snapshot(current)
                current.end_date = d["start_date"]
                current.save()
                log_action(request.user, AuditLog.Action.UPDATE, current, before, snapshot(current))
            new = SquadMembership.objects.create(
                player=player, team=team, sport_id=team.sport_id, position=d["position"],
                jersey_number=d.get("jersey_number"), start_date=d["start_date"],
                created_by=request.user,
            )
            log_action(request.user, AuditLog.Action.CREATE, new, after=snapshot(new))
        return Response(SquadMembershipSerializer(new).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=ReleaseSerializer, responses=SquadMembershipSerializer)
    @action(detail=True, methods=["post"])
    def release(self, request, slug=None):
        player = self.get_object()
        s = ReleaseSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        with transaction.atomic():
            current = get_object_or_404(
                SquadMembership.objects.select_for_update(),
                player=player, sport_id=s.validated_data["sport"], end_date__isnull=True)
            if s.validated_data["end_date"] <= current.start_date:
                raise serializers.ValidationError({"end_date": "Must be after the stint started."})
            before = snapshot(current)
            current.end_date = s.validated_data["end_date"]
            current.save()
            log_action(request.user, AuditLog.Action.UPDATE, current, before, snapshot(current))
        return Response(SquadMembershipSerializer(current).data)


class SquadMembershipViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    """Direct stint editing (corrections). Use players/{slug}/transfer/ for moves."""

    queryset = SquadMembership.objects.select_related("player", "team", "position")
    serializer_class = SquadMembershipSerializer
    permission_classes = [ReadOnlyOrSuperAdmin]
    filterset_fields = ["team", "player", "sport", "position"]

    def get_queryset(self):
        qs = super().get_queryset()
        if self.request.query_params.get("current") == "true":
            qs = qs.filter(end_date__isnull=True)
        return qs

    def perform_create(self, serializer):
        instance = serializer.save(sport_id=serializer.validated_data["team"].sport_id,
                                   created_by=self.request.user)
        log_action(self.request.user, AuditLog.Action.CREATE, instance, after=snapshot(instance))

    def perform_update(self, serializer):
        before = snapshot(serializer.instance)
        team = serializer.validated_data.get("team", serializer.instance.team)
        instance = serializer.save(sport_id=team.sport_id)
        log_action(self.request.user, AuditLog.Action.UPDATE, instance, before, snapshot(instance))
