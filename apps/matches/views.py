from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.response import Response

from core.audit import AuditedViewSetMixin, log_action, snapshot
from core.filters import SportParamMixin, date_param, int_param
from core.models import AuditLog
from core.permissions import ReadOnlyOrSportStaff, ReadOnlyOrSuperAdmin, is_admin_of, is_super_admin

from . import services
from .models import Match, MatchClock, MatchEvent, Venue
from .serializers import (
    ClockActionSerializer,
    EventWriteSerializer,
    LineupWriteSerializer,
    MatchDetailSerializer,
    MatchEventSerializer,
    MatchFormatSerializer,
    MatchListSerializer,
    MatchWriteSerializer,
    ReporterAssignSerializer,
    ScoreSerializer,
    StatusSerializer,
    VenueSerializer,
    lineups_payload,
)


class VenueViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    queryset = Venue.objects.all()
    serializer_class = VenueSerializer
    permission_classes = [ReadOnlyOrSuperAdmin]
    lookup_field = "slug"
    filterset_fields = ["is_active"]
    search_fields = ["name"]


class MatchViewSet(SportParamMixin, AuditedViewSetMixin, viewsets.ModelViewSet):
    """
    Public: list / retrieve. Admin of the sport: create, edit, delete (scheduled only).
    Reporter actions (status, clock, lineups, events, score) are sub-routes below.
    """

    permission_classes = [ReadOnlyOrSportStaff]
    ordering_fields = ["scheduled_at", "id"]
    ordering = ["scheduled_at", "id"]

    def get_queryset(self):
        qs = Match.objects.select_related(
            "sport", "competition", "home_team", "away_team", "venue", "clock",
            "stage", "group", "knockout_tie").prefetch_related("period_scores")
        if self.action == "retrieve":
            qs = qs.prefetch_related(
                "events__event_type", "events__player", "events__related_player",
                "lineup_entries__player", "lineup_entries__position", "reporters__user")
        p = self.request.query_params
        qs = self.filter_by_sport(qs)
        if p.get("status"):
            qs = qs.filter(status__in=[s.strip().upper() for s in p["status"].split(",")])
        if p.get("competition"):
            qs = qs.filter(competition_id=int_param(p, "competition"))
        if p.get("friendly") in ("true", "false"):
            qs = qs.filter(competition__isnull=p["friendly"] == "true")
        for key, field in (("stage", "stage_id"), ("group", "group_id"),
                           ("knockout_tie", "knockout_tie_id")):
            if p.get(key):
                qs = qs.filter(**{field: int_param(p, key)})
        if p.get("team"):
            t = p["team"]
            qs = qs.filter(Q(home_team_id=t) | Q(away_team_id=t)) if t.isdecimal() else \
                qs.filter(Q(home_team__slug=t) | Q(away_team__slug=t))
        if p.get("venue"):
            v = p["venue"]
            qs = qs.filter(venue_id=v) if v.isdecimal() else qs.filter(venue__slug=v)
        for key, lookup in (("date", "scheduled_at__date"), ("date_from", "scheduled_at__date__gte"),
                            ("date_to", "scheduled_at__date__lte")):
            day = date_param(p, key)
            if day is not None:
                qs = qs.filter(**{lookup: day})
        if p.get("assigned") == "me":
            user = self.request.user
            if not user.is_authenticated:
                return qs.none()
            qs = qs.filter(reporters__user=user)
        return qs

    def get_serializer_class(self):
        if self.action in ("create", "update", "partial_update"):
            return MatchWriteSerializer
        if self.action == "retrieve":
            return MatchDetailSerializer
        return MatchListSerializer

    def _respond(self, match, code=status.HTTP_200_OK):
        match = self.get_queryset().prefetch_related(
            "events__event_type", "events__player", "events__related_player",
            "lineup_entries__player", "lineup_entries__position", "reporters__user",
        ).get(pk=match.pk)
        return Response(MatchDetailSerializer(match, context=self.get_serializer_context()).data,
                        status=code)

    # ---------------------------------------------------------------- CRUD

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        if not is_admin_of(request.user, serializer.validated_data["sport"].id):
            raise PermissionDenied("Only an Admin of this sport can schedule matches.")
        match = serializer.save()
        log_action(request.user, AuditLog.Action.CREATE, match, after=snapshot(match))
        return self._respond(match, status.HTTP_201_CREATED)

    def update(self, request, *args, **kwargs):
        # Saving writes the whole row, so edit the locked, current one: otherwise a goal
        # logged while the form was being saved would be overwritten with the old score.
        with transaction.atomic():
            match = services.lock_match(self.get_object().pk)
            services.require_admin(request.user, match)
            serializer = self.get_serializer(match, data=request.data,
                                             partial=kwargs.get("partial", False))
            serializer.is_valid(raise_exception=True)
            before = snapshot(match)
            match = serializer.save()
            log_action(request.user, AuditLog.Action.UPDATE, match, before, snapshot(match))
        return self._respond(match)

    def destroy(self, request, *args, **kwargs):
        with transaction.atomic():
            match = services.lock_match(self.get_object().pk)
            services.require_admin(request.user, match)
            started = match.status != Match.Status.SCHEDULED or match.started_at is not None
            if started and not is_super_admin(request.user):
                raise ValidationError("Only matches that haven't started can be deleted; cancel it instead.")
            self.perform_destroy(match)
        return Response(status=status.HTTP_204_NO_CONTENT)

    # ---------------------------------------------------------------- live actions

    @extend_schema(request=StatusSerializer, responses=MatchDetailSerializer)
    @action(detail=True, methods=["post"], url_path="status")
    def change_status(self, request, pk=None):
        s = StatusSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        match = services.change_status(request.user, self.get_object().pk, s.validated_data["status"],
                                       s.validated_data.get("scheduled_at"))
        return self._respond(match)

    @extend_schema(request=ScoreSerializer, responses=MatchDetailSerializer)
    @action(detail=True, methods=["put"], url_path="score")
    def score(self, request, pk=None):
        s = ScoreSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        match = services.set_score(request.user, self.get_object().pk, s.validated_data)
        return self._respond(match)

    @extend_schema(request=MatchFormatSerializer, responses=MatchDetailSerializer)
    @action(detail=True, methods=["patch"], url_path="format")
    def match_format(self, request, pk=None):
        """Admin or assigned Reporter: change sets to play / set targets before kick-off."""
        s = MatchFormatSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        match = services.change_format(request.user, self.get_object().pk, s.validated_data)
        return self._respond(match)

    @extend_schema(request=ClockActionSerializer, responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get", "post"], url_path="clock")
    def clock(self, request, pk=None):
        match = self.get_object()
        if request.method == "GET":
            clock = MatchClock.objects.filter(match=match).first()
            if clock is None:
                return Response({"detail": "This match has no clock."}, status=status.HTTP_404_NOT_FOUND)
            return Response(services.clock_state(match, clock))
        s = ClockActionSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        match, clock = services.clock_action(request.user, match.pk, s.validated_data["action"],
                                             s.validated_data.get("seconds"))
        return Response(services.clock_state(match, clock))

    @extend_schema(request=LineupWriteSerializer, responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get", "put"], url_path="lineups")
    def lineups(self, request, pk=None):
        match = self.get_object()
        if request.method == "PUT":
            s = LineupWriteSerializer(data=request.data)
            s.is_valid(raise_exception=True)
            services.set_lineup(request.user, match.pk, s.validated_data["team"],
                                s.validated_data["entries"])
            match = self.get_queryset().prefetch_related(
                "lineup_entries__player", "lineup_entries__position").get(pk=match.pk)
        return Response(lineups_payload(match))

    @extend_schema(responses=OpenApiTypes.OBJECT)
    @action(detail=True, methods=["get"], url_path="control-panel")
    def control_panel(self, request, pk=None):
        """Reporter screen: action buttons and each team's on-court / bench player grid."""
        return Response(services.control_panel(request.user, self.get_object()))

    @extend_schema(request=EventWriteSerializer, responses=MatchEventSerializer(many=True))
    @action(detail=True, methods=["get", "post"], url_path="events")
    def events(self, request, pk=None):
        match = self.get_object()
        if request.method == "POST":
            s = EventWriteSerializer(data=request.data)
            s.is_valid(raise_exception=True)
            event = services.create_event(request.user, match.pk, s.validated_data)
            event = MatchEvent.objects.select_related("event_type", "player", "related_player",
                                                      "match__sport").get(pk=event.pk)
            return Response(MatchEventSerializer(event).data, status=status.HTTP_201_CREATED)
        events = match.events.select_related("event_type", "player", "related_player", "match__sport")
        if request.query_params.get("include_voided") != "true":
            events = events.filter(is_voided=False)
        return Response(MatchEventSerializer(events, many=True).data)

    @extend_schema(request=None, responses=MatchEventSerializer)
    @action(detail=True, methods=["post"], url_path=r"events/(?P<event_id>\d+)/void")
    def void_event(self, request, pk=None, event_id=None):
        match = self.get_object()
        event = services.void_event(request.user, match.pk, int(event_id))
        event = MatchEvent.objects.select_related("event_type", "player", "related_player",
                                                  "match__sport").get(pk=event.pk)
        return Response(MatchEventSerializer(event).data)

    @extend_schema(request=ReporterAssignSerializer, responses=MatchDetailSerializer)
    @action(detail=True, methods=["post"], url_path="reporters")
    def add_reporter(self, request, pk=None):
        match = self.get_object()
        services.require_admin(request.user, match)
        s = ReporterAssignSerializer(data=request.data)
        s.is_valid(raise_exception=True)
        user = s.validated_data["user"]
        if user.sport_id != match.sport_id:
            raise ValidationError({"user": "This reporter covers another sport."})
        row, created = match.reporters.get_or_create(user=user, defaults={"assigned_by": request.user})
        if created:
            log_action(request.user, AuditLog.Action.CREATE, row, after=snapshot(row))
        return self._respond(match, status.HTTP_201_CREATED if created else status.HTTP_200_OK)

    @extend_schema(request=None, responses={204: None})
    @action(detail=True, methods=["delete"], url_path=r"reporters/(?P<user_id>\d+)")
    def remove_reporter(self, request, pk=None, user_id=None):
        match = self.get_object()
        services.require_admin(request.user, match)
        row = get_object_or_404(match.reporters, user_id=user_id)
        before = snapshot(row)
        row_id = row.pk
        row.delete()
        row.pk = row_id
        log_action(request.user, AuditLog.Action.DELETE, row, before=before)
        return Response(status=status.HTTP_204_NO_CONTENT)
