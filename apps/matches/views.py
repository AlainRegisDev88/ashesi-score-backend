from django.db.models import Prefetch
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from . import services
from .models import LineupEntry, Match, MatchClock, MatchEvent, MatchReporter, Venue
from .serializers import (
    ClockCorrectionSerializer,
    LineupEntrySerializer,
    MatchClockSerializer,
    MatchEventSerializer,
    MatchListSerializer,
    MatchReporterSerializer,
    MatchSerializer,
    VenueSerializer,
)

_EVENTS = MatchEvent.objects.select_related("event_type", "player", "related_player")


class VenueViewSet(viewsets.ModelViewSet):
    queryset = Venue.objects.all()
    serializer_class = VenueSerializer
    filterset_fields = ["is_active"]
    lookup_field = "slug"


class MatchViewSet(viewsets.ModelViewSet):
    filterset_fields = ["sport", "competition", "stage", "group", "status", "venue"]
    ordering_fields = ["scheduled_at"]

    def get_queryset(self):
        queryset = Match.objects.select_related(
            "sport", "competition", "home_team", "away_team", "venue"
        )
        if self.action != "list":
            queryset = queryset.select_related("clock").prefetch_related(
                Prefetch("reporters", queryset=MatchReporter.objects.select_related("user")),
                Prefetch("lineups", queryset=LineupEntry.objects.select_related("player", "position")),
                Prefetch("events", queryset=_EVENTS),
            )
        return queryset

    def get_serializer_class(self):
        return MatchListSerializer if self.action == "list" else MatchSerializer

    def perform_create(self, serializer):
        serializer.save(created_by=self.request.user)


class MatchClockViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Clocks are created automatically when a FULL_LIVE match goes LIVE.
    Reporters drive them through start / pause / correct.
    """

    queryset = MatchClock.objects.select_related("match__sport")
    serializer_class = MatchClockSerializer
    filterset_fields = ["match"]

    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        clock = services.start_clock(request.user, self.get_object())
        return Response(self.get_serializer(clock).data)

    @action(detail=True, methods=["post"])
    def pause(self, request, pk=None):
        clock = services.pause_clock(request.user, self.get_object())
        return Response(self.get_serializer(clock).data)

    @action(detail=True, methods=["post"])
    def correct(self, request, pk=None):
        correction = ClockCorrectionSerializer(data=request.data)
        correction.is_valid(raise_exception=True)
        clock = services.correct_clock(request.user, self.get_object(), **correction.validated_data)
        return Response(self.get_serializer(clock).data)


class MatchReporterViewSet(viewsets.ModelViewSet):
    queryset = MatchReporter.objects.select_related("user")
    serializer_class = MatchReporterSerializer
    filterset_fields = ["match", "user"]

    def perform_create(self, serializer):
        serializer.save(assigned_by=self.request.user)


class LineupEntryViewSet(viewsets.ModelViewSet):
    queryset = LineupEntry.objects.select_related("player", "position")
    serializer_class = LineupEntrySerializer
    filterset_fields = ["match", "team", "is_starter"]


class MatchEventViewSet(
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.UpdateModelMixin,
    mixins.ListModelMixin,
    viewsets.GenericViewSet,
):
    """
    Events are never deleted: POST /events/{id}/void/ instead, so the score
    and stats recalculate and the audit trail holds.
    """

    queryset = _EVENTS
    serializer_class = MatchEventSerializer
    filterset_fields = ["match", "team", "event_type", "player", "is_voided"]

    def perform_create(self, serializer):
        serializer.instance = services.create_event(self.request.user, **serializer.validated_data)

    def perform_update(self, serializer):
        services.update_event(self.request.user, serializer)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        event = services.void_event(request.user, self.get_object())
        return Response(self.get_serializer(event).data, status=status.HTTP_200_OK)
