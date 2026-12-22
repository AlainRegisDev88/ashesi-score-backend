from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from core.models import TimeStampedModel
from sports.models import MatchRulesMixin, rules_constraints


class Venue(TimeStampedModel):
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=120, unique=True)
    description = models.TextField(null=True, blank=True)
    capacity = models.IntegerField(null=True, blank=True)
    photo = models.CharField(max_length=255, null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(capacity__isnull=True) | Q(capacity__gt=0), name="venue_capacity_gt_0"
            )
        ]

    def __str__(self):
        return self.name


class Match(MatchRulesMixin, TimeStampedModel):
    class Status(models.TextChoices):
        SCHEDULED = "SCHEDULED", "Scheduled"
        LIVE = "LIVE", "Live"
        FINISHED = "FINISHED", "Finished"
        POSTPONED = "POSTPONED", "Postponed"
        CANCELLED = "CANCELLED", "Cancelled"

    sport = models.ForeignKey("sports.Sport", on_delete=models.PROTECT, related_name="matches")
    competition = models.ForeignKey(
        "competitions.Competition", on_delete=models.PROTECT, null=True, blank=True,
        related_name="matches",
    )  # NULL = friendly
    stage = models.ForeignKey(
        "competitions.CompetitionStage", on_delete=models.PROTECT, null=True, blank=True,
        related_name="matches",
    )
    group = models.ForeignKey(
        "competitions.StageGroup", on_delete=models.PROTECT, null=True, blank=True,
        related_name="matches",
    )
    knockout_tie = models.ForeignKey(
        "competitions.KnockoutTie", on_delete=models.PROTECT, null=True, blank=True,
        related_name="matches",
    )
    leg_number = models.SmallIntegerField(null=True, blank=True)
    home_team = models.ForeignKey("teams.Team", on_delete=models.PROTECT, related_name="home_matches")
    away_team = models.ForeignKey("teams.Team", on_delete=models.PROTECT, related_name="away_matches")
    venue = models.ForeignKey(Venue, on_delete=models.PROTECT, related_name="matches")
    scheduled_at = models.DateTimeField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SCHEDULED)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    home_score = models.SmallIntegerField(default=0)
    away_score = models.SmallIntegerField(default=0)
    home_shootout_score = models.SmallIntegerField(null=True, blank=True)
    away_shootout_score = models.SmallIntegerField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_matches"
    )

    class Meta:
        verbose_name_plural = "Matches"
        ordering = ["scheduled_at", "id"]
        indexes = [
            models.Index(fields=["competition", "scheduled_at"]),
            models.Index(fields=["sport", "scheduled_at"]),
            models.Index(fields=["status"]),
        ]
        constraints = rules_constraints("match") + [
            models.CheckConstraint(
                condition=~Q(home_team=F("away_team")), name="match_distinct_teams"
            ),
            models.CheckConstraint(
                condition=~Q(status="FINISHED") | Q(finished_at__isnull=False),
                name="match_finished_has_finished_at",
            ),
            models.CheckConstraint(
                condition=Q(home_score__gte=0, away_score__gte=0), name="match_scores_gte_0"
            ),
            models.CheckConstraint(
                condition=(Q(home_shootout_score__isnull=True, away_shootout_score__isnull=True)
                           | Q(home_shootout_score__gte=0, away_shootout_score__gte=0,
                               shootout_enabled=True)),
                name="match_shootout_scores_pair",
            ),
            models.CheckConstraint(
                condition=Q(leg_number__isnull=True) | Q(leg_number__in=[1, 2]),
                name="match_leg_number_1_2",
            ),
            models.CheckConstraint(
                condition=(
                    Q(stage__isnull=True, group__isnull=True, knockout_tie__isnull=True)
                    | Q(stage__isnull=False, group__isnull=False, knockout_tie__isnull=True)
                    | Q(stage__isnull=False, group__isnull=True, knockout_tie__isnull=False)
                ),
                name="match_stage_group_or_tie",
            ),
        ]

    @property
    def is_friendly(self):
        return self.competition_id is None

    @property
    def winner_id(self):
        """Derived: higher score, then higher shootout score. None for a draw or unfinished match."""
        if self.status != self.Status.FINISHED:
            return None
        if self.home_score != self.away_score:
            return self.home_team_id if self.home_score > self.away_score else self.away_team_id
        if self.home_shootout_score is not None and self.home_shootout_score != self.away_shootout_score:
            return (self.home_team_id if self.home_shootout_score > self.away_shootout_score
                    else self.away_team_id)
        return None

    def __str__(self):
        return f"{self.home_team} vs {self.away_team} ({self.scheduled_at:%Y-%m-%d %H:%M})"


class MatchClock(models.Model):
    """Live clock for FULL_LIVE matches. Elapsed time is per period.

    Sports with no clock (volleyball) still get a row: it only tracks the
    current period (set), which moves on by itself when a set is won.

    elapsed = accumulated_seconds + (now - last_started_at while running).
    The sport's clock_direction only changes how it's displayed.
    """

    match = models.OneToOneField(Match, on_delete=models.CASCADE, primary_key=True, related_name="clock")
    current_period = models.SmallIntegerField(default=1)
    is_running = models.BooleanField(default=False)
    accumulated_seconds = models.IntegerField(default=0)
    last_started_at = models.DateTimeField(null=True, blank=True)
    added_time_seconds = models.IntegerField(default=0)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(current_period__gte=1), name="clock_period_gte_1"),
            models.CheckConstraint(
                condition=Q(accumulated_seconds__gte=0, added_time_seconds__gte=0),
                name="clock_seconds_gte_0",
            ),
            models.CheckConstraint(
                condition=Q(is_running=False) | Q(last_started_at__isnull=False),
                name="clock_running_has_start",
            ),
        ]

    def elapsed_seconds(self, now=None):
        elapsed = self.accumulated_seconds
        if self.is_running and self.last_started_at:
            now = now or timezone.now()
            elapsed += max(0, int((now - self.last_started_at).total_seconds()))
        return elapsed

    def __str__(self):
        return f"Clock for match #{self.match_id}"


class PeriodScore(models.Model):
    """Points scored in one period: a set in volleyball, a quarter in basketball.

    FULL_LIVE matches rebuild these from events; SCORE_ONLY / RESULTS_ONLY matches
    get them from the score form. For set-based sports the match score is the
    number of sets won, and these rows hold each set's points.
    """

    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name="period_scores")
    period = models.SmallIntegerField()
    home_points = models.SmallIntegerField(default=0)
    away_points = models.SmallIntegerField(default=0)
    is_complete = models.BooleanField(default=False)

    class Meta:
        ordering = ["match", "period"]
        constraints = [
            models.UniqueConstraint(fields=["match", "period"], name="periodscore_unique_period"),
            models.CheckConstraint(condition=Q(period__gte=1), name="periodscore_period_gte_1"),
            models.CheckConstraint(
                condition=Q(home_points__gte=0, away_points__gte=0), name="periodscore_points_gte_0"
            ),
        ]

    @property
    def winner_side(self):
        if not self.is_complete or self.home_points == self.away_points:
            return None
        return "home" if self.home_points > self.away_points else "away"

    def __str__(self):
        return f"Match #{self.match_id} period {self.period}: {self.home_points}-{self.away_points}"


class MatchReporter(models.Model):
    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name="reporters")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="assigned_matches"
    )
    assigned_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["match", "user"], name="matchreporter_unique")
        ]

    def __str__(self):
        return f"{self.user} on match #{self.match_id}"


class LineupEntry(models.Model):
    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name="lineup_entries")
    team = models.ForeignKey("teams.Team", on_delete=models.PROTECT, related_name="+")
    player = models.ForeignKey("teams.Player", on_delete=models.PROTECT, related_name="lineup_entries")
    position = models.ForeignKey("sports.Position", on_delete=models.PROTECT, null=True, blank=True)
    jersey_number = models.SmallIntegerField(null=True, blank=True)  # snapshot
    is_starter = models.BooleanField()

    class Meta:
        ordering = ["team", "-is_starter", "id"]
        indexes = [models.Index(fields=["match", "team"])]
        constraints = [
            models.UniqueConstraint(fields=["match", "player"], name="lineup_unique_player")
        ]

    def __str__(self):
        return f"{self.player} ({'starter' if self.is_starter else 'bench'})"


class MatchEvent(models.Model):
    """Never hard-deleted: voided instead, so scores and stats recalculate correctly."""

    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name="events")
    event_type = models.ForeignKey("sports.EventType", on_delete=models.PROTECT, related_name="+")
    team = models.ForeignKey("teams.Team", on_delete=models.PROTECT, related_name="+")
    player = models.ForeignKey(
        "teams.Player", on_delete=models.PROTECT, null=True, blank=True, related_name="events"
    )
    related_player = models.ForeignKey(
        "teams.Player", on_delete=models.PROTECT, null=True, blank=True, related_name="related_events"
    )  # assist provider, or the player coming on
    period = models.SmallIntegerField(null=True, blank=True)  # NULL only for shootout kicks
    # Elapsed within the period. NULL for shootout kicks and for sports with no clock.
    clock_seconds = models.IntegerField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    is_voided = models.BooleanField(default=False)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    voided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["period", "clock_seconds", "id"]
        indexes = [
            models.Index(fields=["match", "period", "clock_seconds"]),
            models.Index(fields=["player", "event_type"], condition=Q(is_voided=False),
                         name="event_player_stats"),
            models.Index(fields=["team", "event_type"], condition=Q(is_voided=False),
                         name="event_team_stats"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(period__isnull=True, clock_seconds__isnull=True)
                | Q(period__gte=1, clock_seconds__isnull=True)
                | Q(period__gte=1, clock_seconds__gte=0),
                name="event_period_clock_pair",
            ),
            models.CheckConstraint(
                condition=Q(is_voided=False)
                | Q(voided_by__isnull=False, voided_at__isnull=False),
                name="event_void_attribution",
            ),
        ]

    def __str__(self):
        voided = "[VOID] " if self.is_voided else ""
        return f"{voided}{self.event_type.code} #{self.pk} in match #{self.match_id}"
