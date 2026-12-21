from rest_framework import viewsets

from .models import EventType, Position, Sport
from .serializers import EventTypeSerializer, PositionSerializer, SportSerializer


class SportViewSet(viewsets.ModelViewSet):
    queryset = Sport.objects.all()
    serializer_class = SportSerializer
    lookup_field = "slug"
    filterset_fields = ["is_active"]


class PositionViewSet(viewsets.ModelViewSet):
    queryset = Position.objects.select_related("sport")
    serializer_class = PositionSerializer
    filterset_fields = ["sport"]


class EventTypeViewSet(viewsets.ModelViewSet):
    queryset = EventType.objects.select_related("sport")
    serializer_class = EventTypeSerializer
    filterset_fields = ["sport", "is_shootout", "is_active"]
