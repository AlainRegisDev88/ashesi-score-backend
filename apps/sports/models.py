from django.db import models

from core.models import TimeStampedModel


class CoverageTier(models.TextChoices):
    FULL_LIVE = "FULL_LIVE", "Full Live"
    SCORE_ONLY = "SCORE_ONLY", "Score Only"
    RESULTS_ONLY = "RESULTS_ONLY", "Results Only"


# Fields of the match rules block (Data Model v2 section 2.1). Values cascade
# Sport -> Competition -> Match and are copied at creation time, never looked
# up live.
RULES_FIELDS = (
    "coverage_tier",
    "period_count",
    "period_length_seconds",
    "has_stoppage_time",
    "extra_time_enabled",
    "extra_time_period_length_seconds",
    "extra_time_max_periods",
    "shootout_enabled",
)


def copy_rules(source):
    """Return the rules-block values of a Sport or Competition as a dict."""
    return {field: getattr(source, field) for field in RULES_FIELDS}


class MatchRulesMixin(models.Model):
    CoverageTier = CoverageTier

    coverage_tier = models.CharField(
        max_length=12, choices=CoverageTier.choices, default=CoverageTier.FULL_LIVE
    )
    period_count = models.PositiveSmallIntegerField(default=2)
    period_length_seconds = models.PositiveIntegerField(default=2700)
    has_stoppage_time = models.BooleanField(default=True)
    extra_time_enabled = models.BooleanField(default=False)
    extra_time_period_length_seconds = models.PositiveIntegerField(null=True, blank=True)
    extra_time_max_periods = models.PositiveSmallIntegerField(
        null=True, blank=True, help_text="Empty = unlimited."
    )
    shootout_enabled = models.BooleanField(default=False)

    class Meta:
        abstract = True


def rules_constraints(prefix):
    """CHECK constraints for the rules block; each model passes a unique prefix."""
    return [
        models.CheckConstraint(
            condition=models.Q(period_count__gt=0), name=f"{prefix}_period_count_gt_0"
        ),
        models.CheckConstraint(
            condition=models.Q(period_length_seconds__gt=0),
            name=f"{prefix}_period_length_gt_0",
        ),
        models.CheckConstraint(
            condition=models.Q(extra_time_enabled=True)
            | models.Q(extra_time_period_length_seconds__isnull=True),
            name=f"{prefix}_extra_time_length_only_if_enabled",
        ),
    ]


class Sport(MatchRulesMixin, TimeStampedModel):
    class ClockDirection(models.TextChoices):
        UP = "UP", "Up"
        DOWN = "DOWN", "Down"

    name = models.CharField(max_length=50, unique=True)
    slug = models.SlugField(max_length=60, unique=True)
    clock_direction = models.CharField(
        max_length=4, choices=ClockDirection.choices, default=ClockDirection.UP
    )
    period_label = models.CharField(max_length=20, default="Half")
    starters_count = models.PositiveSmallIntegerField(default=11)
    points_for_win = models.SmallIntegerField(default=3)
    points_for_draw = models.SmallIntegerField(
        null=True, blank=True, default=1, help_text="Empty = draws are impossible."
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = rules_constraints("sport") + [
            models.CheckConstraint(
                condition=models.Q(starters_count__gt=0), name="sport_starters_count_gt_0"
            ),
        ]

    def __str__(self):
        return self.name


class Position(TimeStampedModel):
    sport = models.ForeignKey(Sport, on_delete=models.PROTECT, related_name="positions")
    code = models.CharField(max_length=10)
    name = models.CharField(max_length=50)

    class Meta:
        unique_together = ("sport", "code")
        ordering = ["sport", "name"]

    def __str__(self):
        return f"{self.sport.name} - {self.name} ({self.code})"


class EventType(TimeStampedModel):
    class RelatedPlayerRole(models.TextChoices):
        NONE = "NONE", "None"
        ASSIST = "ASSIST", "Assist"
        PLAYER_IN = "PLAYER_IN", "Player In"

    sport = models.ForeignKey(Sport, on_delete=models.PROTECT, related_name="event_types")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=50)
    points = models.SmallIntegerField(default=0)
    # True = own goal: the points go to the opposing team.
    credits_opponent = models.BooleanField(default=False)
    is_shootout = models.BooleanField(default=False)
    related_player_role = models.CharField(
        max_length=10, choices=RelatedPlayerRole.choices, default=RelatedPlayerRole.NONE
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        unique_together = ("sport", "code")
        ordering = ["sport", "code"]

    def __str__(self):
        return f"{self.sport.name} - {self.name}"
