import hashlib

from django.db import transaction
from drf_spectacular.utils import extend_schema
from rest_framework import mixins, viewsets
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle, SimpleRateThrottle
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView

from core.audit import AuditedViewSetMixin, log_action, snapshot
from core.models import AuditLog
from core.permissions import IsSuperAdmin

from .models import User
from .serializers import (
    ChangePasswordSerializer,
    LoginSerializer,
    MeSerializer,
    TokenPairSerializer,
    UserSerializer,
)


class LoginAccountThrottle(SimpleRateThrottle):
    """Limits tries per email address, wherever they come from (an IP address can be faked)."""

    scope = "login_account"

    def get_cache_key(self, request, view):
        email = request.data.get("email") if isinstance(request.data, dict) else None
        if not isinstance(email, str) or not email.strip():
            return None
        ident = hashlib.sha256(email.strip().lower().encode()).hexdigest()
        return self.cache_format % {"scope": self.scope, "ident": ident}


class LoginView(TokenObtainPairView):
    """Rate-limited to slow password guessing: per IP address (LOGIN_THROTTLE_RATE) and per
    account (LOGIN_ACCOUNT_THROTTLE_RATE), 10/min each by default."""

    serializer_class = LoginSerializer
    throttle_classes = [ScopedRateThrottle, LoginAccountThrottle]
    throttle_scope = "login"


@extend_schema(responses=MeSerializer, tags=["auth"])
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def me(request):
    return Response(MeSerializer(request.user).data)


@extend_schema(request=ChangePasswordSerializer, responses=TokenPairSerializer, tags=["auth"])
@api_view(["POST"])
@permission_classes([IsAuthenticated])
def change_password(request):
    """Signs out every device; the new tokens in the answer keep this one signed in."""
    serializer = ChangePasswordSerializer(data=request.data, context={"request": request})
    serializer.is_valid(raise_exception=True)
    request.user.set_password(serializer.validated_data["new_password"])
    request.user.save()
    refresh = RefreshToken.for_user(request.user)
    return Response({"access": str(refresh.access_token), "refresh": str(refresh)})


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
        with transaction.atomic():
            self._keep_a_super_admin(serializer)
            instance = serializer.save()
        after = snapshot(instance)
        for d in (before, after):
            d.pop("password", None)
        log_action(self.request.user, AuditLog.Action.UPDATE, instance, before=before, after=after)

    def _keep_a_super_admin(self, serializer):
        """Refuse a change that would leave nobody able to manage the platform."""
        # Locked, so two Super Admins can't remove each other at the same moment.
        active = set(User.objects.select_for_update()
                     .filter(role=User.Role.SUPER_ADMIN, is_active=True)
                     .order_by("pk").values_list("pk", flat=True))
        data, user = serializer.validated_data, serializer.instance
        stays = (data.get("role", user.role) == User.Role.SUPER_ADMIN
                 and data.get("is_active", user.is_active))
        if active == {user.pk} and not stays:
            raise ValidationError("This is the only active Super Admin. Make someone else one first.")
