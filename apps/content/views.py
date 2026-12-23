from django.db.models import Q
from rest_framework import viewsets
from rest_framework.exceptions import PermissionDenied

from core.audit import AuditedViewSetMixin
from core.permissions import ReadOnlyOrSportStaff, is_admin_of, is_staff_of, is_super_admin

from .models import Award, NewsArticle
from .serializers import AwardSerializer, NewsArticleSerializer


def can_edit_article(user, article):
    if is_super_admin(user):
        return True
    if article.sport_id is None:
        return False
    return is_admin_of(user, article.sport_id) or (
        is_staff_of(user, article.sport_id) and article.author_id == user.id)


class NewsArticleViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    """Public sees PUBLISHED only. Staff also see drafts in their sport (Super Admin: all).

    ?sport=<slug|id> for sport news, ?sport=general for general news.
    """

    serializer_class = NewsArticleSerializer
    permission_classes = [ReadOnlyOrSportStaff]
    lookup_field = "slug"
    filterset_fields = ["status", "author"]
    search_fields = ["title"]

    def get_queryset(self):
        user = self.request.user
        qs = NewsArticle.objects.select_related("author", "sport")
        visible = Q(status=NewsArticle.Status.PUBLISHED)
        if is_super_admin(user):
            visible = Q()
        elif user.is_authenticated and user.sport_id:
            visible |= Q(sport_id=user.sport_id)
        qs = qs.filter(visible)
        sport = self.request.query_params.get("sport")
        if sport == "general":
            qs = qs.filter(sport__isnull=True)
        elif sport:
            qs = qs.filter(sport_id=sport) if sport.isdecimal() else qs.filter(sport__slug=sport)
        return qs

    def check_object_permissions(self, request, obj):
        super().check_object_permissions(request, obj)
        if request.method not in ("GET", "HEAD", "OPTIONS") and not can_edit_article(request.user, obj):
            raise PermissionDenied("You can't change this article.")


class AwardViewSet(AuditedViewSetMixin, viewsets.ModelViewSet):
    serializer_class = AwardSerializer
    permission_classes = [ReadOnlyOrSportStaff]
    filterset_fields = ["award_type", "competition", "match", "player", "team"]

    def get_queryset(self):
        qs = Award.objects.select_related("competition", "match", "player", "team")
        sport = self.request.query_params.get("sport")
        if sport:
            key = "sport_id" if sport.isdecimal() else "sport__slug"
            qs = qs.filter(Q(**{f"competition__{key}": sport}) | Q(**{f"match__{key}": sport}))
        return qs

    def _check(self, award):
        if not is_admin_of(self.request.user, award.sport_id) and not (
                is_staff_of(self.request.user, award.sport_id)
                and award.awarded_by_id == self.request.user.id):
            raise PermissionDenied("You can't change this award.")

    def check_object_permissions(self, request, obj):
        super().check_object_permissions(request, obj)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            self._check(obj)
