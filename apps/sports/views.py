from rest_framework import viewsets

from core.mixins import SuperAdminWriteMixin

from .models import EventType, Position, Sport
from .serializers import EventTypeSerializer, PositionSerializer, SportSerializer


class SportViewSet(SuperAdminWriteMixin, viewsets.ModelViewSet):
    queryset = Sport.objects.all()
    serializer_class = SportSerializer
    lookup_field = "slug"
    filterset_fields = ["is_active"]


class PositionViewSet(SuperAdminWriteMixin, viewsets.ModelViewSet):
    queryset = Position.objects.select_related("sport")
    serializer_class = PositionSerializer
    filterset_fields = ["sport"]


class EventTypeViewSet(SuperAdminWriteMixin, viewsets.ModelViewSet):
    queryset = EventType.objects.select_related("sport")
    serializer_class = EventTypeSerializer
    filterset_fields = ["sport", "is_shootout", "is_active"]
