from django.db import models
from django.db.models import Q

from core.models import TimeStampedModel

RULE_FIELDS = [
    "coverage_tier",
    "period_count",
    "period_length_seconds",
    "has_stoppage_time",
    "extra_time_enabled",
    "extra_time_period_length_seconds",
    "extra_time_max_periods",
    "shootout_enabled",
    "set_points_target",
    "deciding_set_points_target",
    "set_win_margin",
]


class CoverageTier(models.TextChoices):
    FULL_LIVE = "FULL_LIVE", "Full live"
    SCORE_ONLY = "SCORE_ONLY", "Score only"
    RESULTS_ONLY = "RESULTS_ONLY", "Results only"


class ScoringMode(models.TextChoices):
    POINTS = "POINTS", "Points (goals, baskets)"
    SETS = "SETS", "Sets (volleyball)"


class MatchRulesMixin(models.Model):
    """The match rules block (Data Model v2.0, 2.1).

    Cascades Sport (defaults) -> Competition (defaults) -> Match (effective
    values). Values are copied when the child row is created, never looked up
    live, so editing a Competition later doesn't change existing matches.
    """

    coverage_tier = models.CharField(
        max_length=12, choices=CoverageTier.choices, default=CoverageTier.FULL_LIVE
    )
    period_count = models.SmallIntegerField(default=2)
    period_length_seconds = models.IntegerField(default=2700)
    has_stoppage_time = models.BooleanField(default=False)
    extra_time_enabled = models.BooleanField(default=False)
    extra_time_period_length_seconds = models.IntegerField(null=True, blank=True)
    extra_time_max_periods = models.SmallIntegerField(null=True, blank=True)  # NULL = unlimited
    shootout_enabled = models.BooleanField(default=False)
    # Set-based sports only (scoring_mode SETS): period_count is the most sets a
    # match can have (best of 5 -> 5). A set is won by reaching the target with
    # a lead of at least set_win_margin; the last set uses the deciding target.
    set_points_target = models.SmallIntegerField(null=True, blank=True)
    deciding_set_points_target = models.SmallIntegerField(null=True, blank=True)
    set_win_margin = models.SmallIntegerField(null=True, blank=True)

    class Meta:
        abstract = True

    @property
    def sets_to_win(self) -> int:
        return self.period_count // 2 + 1

    def set_target(self, period):
        if period == self.period_count and self.deciding_set_points_target:
            return self.deciding_set_points_target
        return self.set_points_target

    def copy_rules_from(self, source):
        for field in RULE_FIELDS:
            setattr(self, field, getattr(source, field))

    def rules_dict(self):
        return {field: getattr(self, field) for field in RULE_FIELDS}


def rules_constraints(prefix):
    return [
        models.CheckConstraint(condition=Q(period_count__gt=0), name=f"{prefix}_period_count_gt_0"),
        models.CheckConstraint(
            condition=Q(period_length_seconds__gt=0), name=f"{prefix}_period_length_gt_0"
        ),
        models.CheckConstraint(
            condition=Q(extra_time_enabled=False)
            | Q(extra_time_period_length_seconds__isnull=False),
            name=f"{prefix}_extra_time_length_required",
        ),
        models.CheckConstraint(
            condition=Q(extra_time_period_length_seconds__isnull=True)
            | Q(extra_time_period_length_seconds__gt=0),
            name=f"{prefix}_extra_time_length_gt_0",
        ),
        models.CheckConstraint(
            condition=Q(extra_time_max_periods__isnull=True) | Q(extra_time_max_periods__gt=0),
            name=f"{prefix}_extra_time_max_gt_0",
        ),
        models.CheckConstraint(
            condition=Q(coverage_tier__in=CoverageTier.values), name=f"{prefix}_coverage_tier_valid"
        ),
        models.CheckConstraint(
            condition=Q(set_points_target__isnull=True) | Q(set_points_target__gt=0),
            name=f"{prefix}_set_target_gt_0",
        ),
        models.CheckConstraint(
            condition=Q(deciding_set_points_target__isnull=True)
            | Q(deciding_set_points_target__gt=0),
            name=f"{prefix}_deciding_set_target_gt_0",
        ),
        models.CheckConstraint(
            condition=Q(set_win_margin__isnull=True) | Q(set_win_margin__gte=1),
            name=f"{prefix}_set_margin_gte_1",
        ),
    ]


class Sport(MatchRulesMixin, TimeStampedModel):
    class ClockDirection(models.TextChoices):
        UP = "UP", "Counts up"
        DOWN = "DOWN", "Counts down"

    name = models.CharField(max_length=50, unique=True)
    slug = models.SlugField(max_length=60, unique=True)
    clock_direction = models.CharField(
        max_length=4, choices=ClockDirection.choices, default=ClockDirection.UP
    )
    period_label = models.CharField(max_length=20, default="Half")
    scoring_mode = models.CharField(
        max_length=6, choices=ScoringMode.choices, default=ScoringMode.POINTS
    )
    has_clock = models.BooleanField(default=True)  # False: no game clock (volleyball)
    starters_count = models.SmallIntegerField(default=11)
    points_for_win = models.SmallIntegerField(default=3)
    points_for_draw = models.SmallIntegerField(null=True, blank=True, default=1)  # NULL = no draws
    # Set-based sports: table points when the match goes to the deciding set
    # (FIVB 3-2-1: 3-0/3-1 win = 3, 3-2 win = 2, 2-3 loss = 1). NULL = same as a normal win/loss.
    points_for_narrow_win = models.SmallIntegerField(null=True, blank=True)
    points_for_narrow_loss = models.SmallIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = rules_constraints("sport") + [
            models.CheckConstraint(condition=Q(starters_count__gt=0), name="sport_starters_gt_0"),
            models.CheckConstraint(
                condition=Q(clock_direction__in=["UP", "DOWN"]), name="sport_clock_direction_valid"
            ),
            models.CheckConstraint(
                condition=Q(scoring_mode__in=ScoringMode.values), name="sport_scoring_mode_valid"
            ),
            models.CheckConstraint(
                condition=Q(scoring_mode="POINTS") | Q(set_points_target__isnull=False),
                name="sport_sets_need_target",
            ),
        ]

    @property
    def uses_sets(self):
        return self.scoring_mode == ScoringMode.SETS

    def __str__(self):
        return self.name


class Position(models.Model):
    sport = models.ForeignKey(Sport, on_delete=models.PROTECT, related_name="positions")
    code = models.CharField(max_length=10)
    name = models.CharField(max_length=50)

    class Meta:
        ordering = ["sport", "id"]
        constraints = [
            models.UniqueConstraint(fields=["sport", "code"], name="position_unique_code_per_sport")
        ]

    def __str__(self):
        return f"{self.sport.name} - {self.name} ({self.code})"


class EventType(TimeStampedModel):
    class RelatedPlayerRole(models.TextChoices):
        NONE = "NONE", "None"
        ASSIST = "ASSIST", "Assist"
        PLAYER_IN = "PLAYER_IN", "Player coming on"

    sport = models.ForeignKey(Sport, on_delete=models.PROTECT, related_name="event_types")
    code = models.CharField(max_length=30)
    name = models.CharField(max_length=50)
    points = models.SmallIntegerField(default=0)
    credits_opponent = models.BooleanField(default=False)  # own goal: points go to the other team
    is_shootout = models.BooleanField(default=False)
    # The reporter must pick who did it (a kill, a card). False: a team-only action (a plain point).
    player_required = models.BooleanField(default=False)
    related_player_role = models.CharField(
        max_length=10, choices=RelatedPlayerRole.choices, default=RelatedPlayerRole.NONE
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sport", "id"]
        constraints = [
            models.UniqueConstraint(fields=["sport", "code"], name="eventtype_unique_code_per_sport"),
            models.CheckConstraint(condition=Q(points__gte=0), name="eventtype_points_gte_0"),
        ]

    def __str__(self):
        return f"{self.sport.name} - {self.name}"


__all__ = ["CoverageTier", "ScoringMode", "MatchRulesMixin", "RULE_FIELDS", "rules_constraints",
           "Sport", "Position", "EventType"]
