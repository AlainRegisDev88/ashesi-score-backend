"""Admin / Super Admin dashboard summary (UI Spec 3.7)."""

import datetime as dt

from django.db.models import Count
from django.utils import timezone
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework.decorators import api_view, permission_classes
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from content.models import NewsArticle
from core.permissions import is_super_admin

from .models import Match
from .serializers import MatchListSerializer

LIST_RELATED = ("sport", "competition", "home_team", "away_team", "venue", "clock")


@extend_schema(responses=OpenApiTypes.OBJECT, tags=["dashboard"])
@api_view(["GET"])
@permission_classes([IsAuthenticated])
def dashboard(request):
    """Admins see their sport; a Super Admin sees everything, or one sport with ?sport=<id|slug>."""
    user = request.user
    matches = Match.objects.select_related(*LIST_RELATED).prefetch_related("period_scores")
    news = NewsArticle.objects.select_related("author", "sport")
    if is_super_admin(user):
        sport = request.query_params.get("sport")
        if sport:
            key = "sport_id" if sport.isdecimal() else "sport__slug"
            matches = matches.filter(**{key: sport})
            news = news.filter(**{key: sport})
    elif user.role == "ADMIN":
        matches = matches.filter(sport_id=user.sport_id)
        news = news.filter(sport_id=user.sport_id)
    else:
        raise PermissionDenied("The dashboard is for Admins and Super Admins.")

    now = timezone.now()
    today = timezone.localdate()
    horizon = now + dt.timedelta(days=14)
    live = matches.filter(status=Match.Status.LIVE).order_by("started_at")
    todays = matches.filter(scheduled_at__date=today).order_by("scheduled_at")
    unassigned = (matches.filter(status=Match.Status.SCHEDULED, scheduled_at__range=(now, horizon),
                                 coverage_tier__in=["FULL_LIVE", "SCORE_ONLY"])
                  .annotate(n=Count("reporters")).filter(n=0).order_by("scheduled_at"))
    ctx = {"request": request}

    def rows(qs, limit=20):
        return MatchListSerializer(qs[:limit], many=True, context=ctx).data

    recent_news = news.order_by("-updated_at")[:5]
    return Response({
        "counts": {
            "live_now": live.count(),
            "today": todays.count(),
            "unassigned_next_14_days": unassigned.count(),
            "draft_news": news.filter(status=NewsArticle.Status.DRAFT).count(),
        },
        "live": rows(live),
        "today": rows(todays),
        "unassigned": rows(unassigned),
        "recent_news": [{"id": a.id, "slug": a.slug, "title": a.title, "status": a.status,
                         "sport": a.sport.slug if a.sport_id else None,
                         "updated_at": a.updated_at} for a in recent_news],
    })
