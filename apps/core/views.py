from rest_framework import viewsets

from .models import AuditLog
from .permissions import IsSuperAdmin
from .serializers import AuditLogSerializer


class AuditLogViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = AuditLog.objects.select_related("user")
    serializer_class = AuditLogSerializer
    permission_classes = [IsSuperAdmin]
    filterset_fields = ["action", "entity_type", "entity_id", "user"]
