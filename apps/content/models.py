from django.conf import settings
from django.db import models
from django.db.models import Q

from core.models import TimeStampedModel


class NewsArticle(TimeStampedModel):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        PUBLISHED = "PUBLISHED", "Published"

    sport = models.ForeignKey(
        "sports.Sport", on_delete=models.PROTECT, null=True, blank=True, related_name="news"
    )  # NULL = general news (Super Admin only)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="articles")
    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=220, unique=True)
    body = models.TextField()
    cover_image = models.CharField(max_length=255, null=True, blank=True)
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.DRAFT)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-published_at", "-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=~Q(status="PUBLISHED") | Q(published_at__isnull=False),
                name="news_published_has_date",
            )
        ]

    def __str__(self):
        return self.title


class Award(TimeStampedModel):
    class AwardType(models.TextChoices):
        COMPETITION = "COMPETITION", "Competition"
        MATCH = "MATCH", "Match"

    title = models.CharField(max_length=100)
    award_type = models.CharField(max_length=11, choices=AwardType.choices)
    competition = models.ForeignKey(
        "competitions.Competition", on_delete=models.PROTECT, null=True, blank=True,
        related_name="awards",
    )
    match = models.ForeignKey(
        "matches.Match", on_delete=models.PROTECT, null=True, blank=True, related_name="awards"
    )
    player = models.ForeignKey(
        "teams.Player", on_delete=models.PROTECT, null=True, blank=True, related_name="awards"
    )
    team = models.ForeignKey(
        "teams.Team", on_delete=models.PROTECT, null=True, blank=True, related_name="awards"
    )
    description = models.TextField(null=True, blank=True)
    awarded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(
                condition=(Q(award_type="COMPETITION", competition__isnull=False, match__isnull=True)
                           | Q(award_type="MATCH", match__isnull=False, competition__isnull=True)),
                name="award_target_matches_type",
            ),
            models.CheckConstraint(
                condition=Q(player__isnull=False) | Q(team__isnull=False),
                name="award_has_recipient",
            ),
        ]

    @property
    def sport_id(self):
        return self.competition.sport_id if self.competition_id else self.match.sport_id

    def __str__(self):
        return self.title
