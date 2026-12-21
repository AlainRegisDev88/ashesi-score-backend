from django.contrib.auth import get_user_model
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core.mixins import ScopedWriteMixin
from core.permissions import IsSuperAdmin

from .serializers import UserSerializer

User = get_user_model()


class UserViewSet(ScopedWriteMixin, viewsets.ModelViewSet):
    """User and role management is for Super Admins only (FR13a)."""

    queryset = User.objects.select_related("sport").order_by("email")
    serializer_class = UserSerializer
    permission_classes = [IsSuperAdmin]
    filterset_fields = ["role", "sport", "is_active"]

    def authorize(self, incoming, action):
        return None  # IsSuperAdmin already applies to every request here

    @action(detail=False, methods=["get"], permission_classes=[IsAuthenticated])
    def me(self, request):
        """The logged-in user's own account."""
        return Response(self.get_serializer(request.user).data)
