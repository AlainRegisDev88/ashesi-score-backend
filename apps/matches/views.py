from django.db.models import Prefetch
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from core.mixins import Incoming, ScopedWriteMixin, SuperAdminWriteMixin
from core.permissions import can_report_match, is_sport_admin, is_super_admin, require
from sports.models import RULES_FIELDS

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

# Fields a Reporter (assigned, not Admin) may change on the match itself.
REPORTER_MATCH_FIELDS = {"status"}
# Before kickoff the Admin may still edit the rules block.
PRE_KICKOFF = {Match.Status.SCHEDULED, Match.Status.POSTPONED}


def require_editable(user, match):
    require(
        match.status != Match.Status.FINISHED or is_super_admin(user),
        "This match is finished; only a Super Admin can change it.",
    )


def require_reporter(user, match):
    require(
        can_report_match(user, match),
        "Only Reporters assigned to this match, or the Admin of its sport, can do this.",
    )
    require_editable(user, match)


class VenueViewSet(SuperAdminWriteMixin, viewsets.ModelViewSet):
    queryset = Venue.objects.all()
    serializer_class = VenueSerializer
    filterset_fields = ["is_active"]
    lookup_field = "slug"


class MatchViewSet(ScopedWriteMixin, viewsets.ModelViewSet):
    filterset_fields = ["sport", "competition", "stage", "group", "status", "venue"]
    ordering_fields = ["scheduled_at"]
    save_user_field = "created_by"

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

    def authorize(self, incoming, action):
        user = self.user
        if action == "delete":
            # Deleting would cascade to events and lineups: cancel instead.
            require(is_super_admin(user), "Matches are cancelled, not deleted; only a Super Admin can delete.")
            return
        if action == "create":
            require(is_sport_admin(user, incoming.sport), "Only the Admin of this sport can schedule its matches.")
            return
        match = incoming.instance
        changed = incoming.changed()
        require_editable(user, match)
        if is_sport_admin(user, match.sport_id):
            require(is_sport_admin(user, incoming.sport), "A match cannot be moved to another sport.")
            require(
                match.status in PRE_KICKOFF or is_super_admin(user) or not (changed & set(RULES_FIELDS)),
                "Match rules can only be edited before kickoff.",
            )
            return
        require(
            can_report_match(user, match) and changed <= REPORTER_MATCH_FIELDS,
            "Reporters can only update the status of matches they are assigned to.",
        )


class MatchClockViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Clocks are created automatically when a FULL_LIVE match goes LIVE.
    Assigned Reporters and the sport's Admin drive them with start / pause /
    correct.
    """

    queryset = MatchClock.objects.select_related("match__sport")
    serializer_class = MatchClockSerializer
    filterset_fields = ["match"]

    def get_clock(self):
        clock = self.get_object()
        require_reporter(self.request.user, clock.match)
        return clock

    @action(detail=True, methods=["post"])
    def start(self, request, pk=None):
        clock = services.start_clock(request.user, self.get_clock())
        return Response(self.get_serializer(clock).data)

    @action(detail=True, methods=["post"])
    def pause(self, request, pk=None):
        clock = services.pause_clock(request.user, self.get_clock())
        return Response(self.get_serializer(clock).data)

    @action(detail=True, methods=["post"])
    def correct(self, request, pk=None):
        clock = self.get_clock()
        correction = ClockCorrectionSerializer(data=request.data)
        correction.is_valid(raise_exception=True)
        clock = services.correct_clock(request.user, clock, **correction.validated_data)
        return Response(self.get_serializer(clock).data)


class MatchReporterViewSet(ScopedWriteMixin, viewsets.ModelViewSet):
    queryset = MatchReporter.objects.select_related("user")
    serializer_class = MatchReporterSerializer
    filterset_fields = ["match", "user"]
    save_user_field = "assigned_by"

    def authorize(self, incoming, action):
        for version in self.versions(incoming):
            require(
                is_sport_admin(self.user, version.match.sport_id),
                "Only the Admin of this sport can assign reporters.",
            )
            require_editable(self.user, version.match)


class LineupEntryViewSet(ScopedWriteMixin, viewsets.ModelViewSet):
    queryset = LineupEntry.objects.select_related("player", "position")
    serializer_class = LineupEntrySerializer
    filterset_fields = ["match", "team", "is_starter"]

    def authorize(self, incoming, action):
        for version in self.versions(incoming):
            require_reporter(self.user, version.match)


class MatchEventViewSet(
    ScopedWriteMixin,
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

    def authorize(self, incoming, action):
        require_reporter(self.user, incoming.match)

    def create_instance(self, serializer):
        return services.create_event(self.user, **serializer.validated_data)

    def update_instance(self, serializer):
        return services.update_event(serializer)

    @action(detail=True, methods=["post"])
    def void(self, request, pk=None):
        event = self.get_object()
        self.authorize(Incoming(instance=event), "void")
        event = services.void_event(request.user, event)
        return Response(self.get_serializer(event).data, status=status.HTTP_200_OK)
