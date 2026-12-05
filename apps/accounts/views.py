from drf_spectacular.utils import extend_schema
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework_simplejwt.views import TokenObtainPairView

from core.audit import AuditedViewSetMixin, log_action, snapshot
from core.models import AuditLog
from core.permissions import IsSuperAdmin

from .models import User
from .serializers import ChangePasswordSerializer, LoginSerializer, MeSerializer, UserSerializer


class LoginView(TokenObtainPairView):
    """Rate-limited per IP (LOGIN_THROTTLE_RATE, default 10/min) to slow password guessing."""

    serializer_class = LoginSerializer
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"


@extend_schema(responses=MeSerializer, tags=["auth"])
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me(request):
    return Response(MeSerializer(request.user).data)


@extend_schema(request=ChangePasswordSerializer, responses={204: None}, tags=["auth"])
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def change_password(request):
    serializer = ChangePasswordSerializer(data=request.data, context={"request": request})
    serializer.is_valid(raise_exception=True)
    request.user.set_password(serializer.validated_data["new_password"])
    request.user.save()
    return Response(status=status.HTTP_204_NO_CONTENT)


class UserViewSet(AuditedViewSetMixin,
                  mixins.ListModelMixin, mixins.RetrieveModelMixin,
                  mixins.CreateModelMixin, mixins.UpdateModelMixin,
                  viewsets.GenericViewSet):
    """Super Admin manages accounts. No hard delete: set is_active=false instead."""

    queryset = User.objects.select_related("sport").order_by("email")
    serializer_class = UserSerializer
    permission_classes = [IsSuperAdmin]
    filterset_fields = ["role", "sport", "is_active"]
    search_fields = ["email", "first_name", "last_name"]

    def perform_create(self, serializer):
        instance = serializer.save()
        after = snapshot(instance)
        after.pop("password", None)
        log_action(self.request.user, AuditLog.Action.CREATE, instance, after=after)

    def perform_update(self, serializer):
        before = snapshot(serializer.instance)
        instance = serializer.save()
        after = snapshot(instance)
        for d in (before, after):
            d.pop("password", None)
        log_action(self.request.user, AuditLog.Action.UPDATE, instance, before=before, after=after)
