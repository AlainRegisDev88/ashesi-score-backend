from rest_framework import viewsets

from core.mixins import ScopedWriteMixin
from core.permissions import is_sport_member, is_staff_member, is_super_admin, require

from .models import Award, NewsArticle
from .serializers import AwardSerializer, NewsArticleSerializer


class NewsArticleViewSet(ScopedWriteMixin, viewsets.ModelViewSet):
    """
    Reporters, Admins and Super Admins publish news for their own sport
    (FR11). General news (no sport) is for Super Admins only.
    """

    serializer_class = NewsArticleSerializer
    filterset_fields = ["sport", "status"]
    lookup_field = "slug"
    save_user_field = "author"

    def get_queryset(self):
        queryset = NewsArticle.objects.select_related("author", "sport")
        # The public only sees published articles; staff also see drafts.
        if not is_staff_member(self.request.user):
            queryset = queryset.filter(status=NewsArticle.Status.PUBLISHED)
        return queryset

    def authorize(self, incoming, action):
        for version in self.versions(incoming):
            if version.sport is None:
                require(is_super_admin(self.user), "Only a Super Admin can publish general news.")
            else:
                require(is_sport_member(self.user, version.sport), "You can only publish news for your sport.")


class AwardViewSet(ScopedWriteMixin, viewsets.ModelViewSet):
    """Same publishing scope as news (FR12); the sport comes from the competition or match."""

    queryset = Award.objects.select_related("awarded_by")
    serializer_class = AwardSerializer
    filterset_fields = ["award_type", "competition", "match", "player", "team"]
    save_user_field = "awarded_by"

    def authorize(self, incoming, action):
        for version in self.versions(incoming):
            target = version.competition or version.match
            require(
                target is not None and is_sport_member(self.user, target.sport_id),
                "You can only give awards for your sport.",
            )
