from django.contrib import admin
from django.urls import include, path
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from drf_spectacular.views import SpectacularAPIView, SpectacularRedocView, SpectacularSwaggerView
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView

from accounts.views import LoginView, UserViewSet, change_password, me
from competitions.views import (
    CompetitionStageViewSet,
    CompetitionTeamViewSet,
    CompetitionViewSet,
    KnockoutTieViewSet,
    RankingRuleViewSet,
    StageGroupTeamViewSet,
    StageGroupViewSet,
)
from content.views import AwardViewSet, NewsArticleViewSet
from core.filters import int_param
from core.images import serve_image, upload_image
from core.views import AuditLogViewSet
from matches.dashboard import dashboard
from matches.views import MatchViewSet, VenueViewSet
from sports.models import Sport
from sports.views import EventTypeViewSet, PositionViewSet, SportViewSet
from teams.leaders import leaders
from teams.stats import top_scorers
from teams.views import ManagerViewSet, PlayerViewSet, SquadMembershipViewSet, TeamViewSet

router = DefaultRouter()
router.register("sports", SportViewSet, basename="sport")
router.register("positions", PositionViewSet, basename="position")
router.register("event-types", EventTypeViewSet, basename="event-type")
router.register("venues", VenueViewSet, basename="venue")
router.register("teams", TeamViewSet, basename="team")
router.register("managers", ManagerViewSet, basename="manager")
router.register("players", PlayerViewSet, basename="player")
router.register("squad-memberships", SquadMembershipViewSet, basename="squad-membership")
router.register("competitions", CompetitionViewSet, basename="competition")
router.register("competition-teams", CompetitionTeamViewSet, basename="competition-team")
router.register("ranking-rules", RankingRuleViewSet, basename="ranking-rule")
router.register("stages", CompetitionStageViewSet, basename="stage")
router.register("stage-groups", StageGroupViewSet, basename="stage-group")
router.register("stage-group-teams", StageGroupTeamViewSet, basename="stage-group-team")
router.register("knockout-ties", KnockoutTieViewSet, basename="knockout-tie")
router.register("matches", MatchViewSet, basename="match")
router.register("news", NewsArticleViewSet, basename="news")
router.register("awards", AwardViewSet, basename="award")
router.register("users", UserViewSet, basename="user")
router.register("audit-logs", AuditLogViewSet, basename="audit-log")


@extend_schema(responses=OpenApiTypes.OBJECT, tags=["stats"])
@api_view(["GET"])
@permission_classes([AllowAny])
def top_scorers_view(request):
    """GET /api/v1/top-scorers/?sport=<id>&competition=<id>&limit=20"""
    p = request.query_params
    return Response(top_scorers(sport_id=int_param(p, "sport"), competition_id=int_param(p, "competition"),
                                limit=int_param(p, "limit", 20, maximum=100)))


@extend_schema(responses=OpenApiTypes.OBJECT, tags=["stats"])
@api_view(["GET"])
@permission_classes([AllowAny])
def leaders_view(request):
    """GET /api/v1/leaders/?sport=<id|slug>&competition=<id>&category=<key>&limit=10

    Player leader rankings for a sport (volleyball: scorers, attackers, blockers,
    servers, setters, diggers, receivers, averaged per set as FIVB does).
    """
    p = request.query_params
    key = p.get("sport")
    if not key:
        raise ValidationError({"sport": "Give a sport id or slug."})
    sport = Sport.objects.filter(**({"id": key} if key.isdecimal() else {"slug": key})).first()
    if sport is None:
        raise ValidationError({"sport": "Unknown sport."})
    return Response(leaders(sport, competition_id=int_param(p, "competition"), category=p.get("category"),
                            limit=int_param(p, "limit", 10, maximum=100)))


@extend_schema(responses=OpenApiTypes.OBJECT, tags=["health"])
@api_view(["GET"])
@permission_classes([AllowAny])
def health(request):
    return Response({"status": "ok"})


api = [
    path("auth/login/", LoginView.as_view(), name="login"),
    path("auth/refresh/", TokenRefreshView.as_view(), name="token-refresh"),
    path("auth/me/", me, name="me"),
    path("auth/change-password/", change_password, name="change-password"),
    path("top-scorers/", top_scorers_view, name="top-scorers"),
    path("leaders/", leaders_view, name="leaders"),
    path("health/", health, name="health"),
    path("images/", upload_image, name="image-upload"),
    path("images/<uuid:image_id>/", serve_image, name="image"),
    path("dashboard/", dashboard, name="dashboard"),
    path("schema/", SpectacularAPIView.as_view(), name="schema"),
    path("docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
    path("redoc/", SpectacularRedocView.as_view(url_name="schema"), name="redoc"),
    path("", include(router.urls)),
]

urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/v1/", include(api)),
]
