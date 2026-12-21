from rest_framework import viewsets

from .models import Award, NewsArticle
from .serializers import AwardSerializer, NewsArticleSerializer


class NewsArticleViewSet(viewsets.ModelViewSet):
    serializer_class = NewsArticleSerializer
    filterset_fields = ["sport", "status"]
    lookup_field = "slug"

    def get_queryset(self):
        queryset = NewsArticle.objects.select_related("author", "sport")
        # The public only sees published articles; staff also see drafts.
        if not self.request.user.is_authenticated:
            queryset = queryset.filter(status=NewsArticle.Status.PUBLISHED)
        return queryset

    def perform_create(self, serializer):
        serializer.save(author=self.request.user)


class AwardViewSet(viewsets.ModelViewSet):
    queryset = Award.objects.select_related("awarded_by")
    serializer_class = AwardSerializer
    filterset_fields = ["award_type", "competition", "match", "player", "team"]

    def perform_create(self, serializer):
        serializer.save(awarded_by=self.request.user)
