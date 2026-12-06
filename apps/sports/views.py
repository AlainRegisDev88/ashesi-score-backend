from rest_framework import viewsets

from core.audit import AuditedViewSetMixin
from core.filters import SportParamMixin
from core.permissions import ReadOnlyOrSuperAdmin

from .models import EventType, Position, Sport
from .serializers import EventTypeSerializer, PositionSerializer, SportDetailSerializer, SportSerializer


class SportViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    queryset = Sport.objects.prefetch_related("positions", "event_types", "ranking_rule_templates")
    permission_classes = [ReadOnlyOrSuperAdmin]
    lookup_field = "slug"
    filterset_fields = ["is_active"]
    pagination_class = None

    def get_serializer_class(self):
        return SportDetailSerializer if self.action == "retrieve" else SportSerializer


class PositionViewSet(SportParamMixin, AuditedViewSetMixin, viewsets.ModelViewSet):
    queryset = Position.objects.select_related("sport")
    serializer_class = PositionSerializer
    permission_classes = [ReadOnlyOrSuperAdmin]
    pagination_class = None

    def get_queryset(self):
        return self.filter_by_sport(super().get_queryset())


class EventTypeViewSet(SportParamMixin, AuditedViewSetMixin, viewsets.ModelViewSet):
    queryset = EventType.objects.select_related("sport")
    serializer_class = EventTypeSerializer
    permission_classes = [ReadOnlyOrSuperAdmin]
    filterset_fields = ["is_shootout", "is_active"]
    pagination_class = None

    def get_queryset(self):
        return self.filter_by_sport(super().get_queryset())
