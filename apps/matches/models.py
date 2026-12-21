from django.conf import settings
from django.db import models
from django.utils import timezone

from competitions.models import Competition, CompetitionStage, KnockoutTie, StageGroup
from core.models import TimeStampedModel
from sports.models import MatchRulesMixin, Sport, rules_constraints


class Venue(TimeStampedModel):
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=120, unique=True)
    description = models.TextField(null=True, blank=True)
    capacity = models.PositiveIntegerField(null=True, blank=True)
    photo = models.CharField(max_length=255, null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(capacity__isnull=True) | models.Q(capacity__gt=0),
                name="venue_capacity_gt_0",
            )
        ]

    def __str__(self):
        return self.name


class Match(MatchRulesMixin, TimeStampedModel):
    """
    A fixture. competition NULL = friendly. The rules block holds the effective
    values for this match, copied from the Competition (or Sport) at creation.
    """

    class Status(models.TextChoices):
        SCHEDULED = "SCHEDULED", "Scheduled"
        LIVE = "LIVE", "Live"
        FINISHED = "FINISHED", "Finished"
        POSTPONED = "POSTPONED", "Postponed"
        CANCELLED = "CANCELLED", "Cancelled"

    sport = models.ForeignKey(Sport, on_delete=models.PROTECT, related_name="matches")
    competition = models.ForeignKey(
        Competition, on_delete=models.PROTECT, null=True, blank=True, related_name="matches"
    )
    stage = models.ForeignKey(
        CompetitionStage, on_delete=models.PROTECT, null=True, blank=True, related_name="matches"
    )
    group = models.ForeignKey(
        StageGroup, on_delete=models.PROTECT, null=True, blank=True, related_name="matches"
    )
    knockout_tie = models.ForeignKey(
        KnockoutTie, on_delete=models.PROTECT, null=True, blank=True, related_name="matches"
    )
    leg_number = models.PositiveSmallIntegerField(
        null=True, blank=True, choices=[(1, "1"), (2, "2")]
    )

    home_team = models.ForeignKey(
        "teams.Team", on_delete=models.PROTECT, related_name="home_matches"
    )
    away_team = models.ForeignKey(
        "teams.Team", on_delete=models.PROTECT, related_name="away_matches"
    )
    venue = models.ForeignKey(Venue, on_delete=models.PROTECT, related_name="matches")

    scheduled_at = models.DateTimeField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.SCHEDULED)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    # Includes extra time. Kept in sync with non-voided events by
    # matches.services.recalculate_score().
    home_score = models.PositiveSmallIntegerField(default=0)
    away_score = models.PositiveSmallIntegerField(default=0)
    home_shootout_score = models.PositiveSmallIntegerField(null=True, blank=True)
    away_shootout_score = models.PositiveSmallIntegerField(null=True, blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="created_matches"
    )

    class Meta:
        verbose_name_plural = "Matches"
        ordering = ["scheduled_at"]
        constraints = rules_constraints("match") + [
            models.CheckConstraint(
                condition=~models.Q(home_team=models.F("away_team")),
                name="match_home_ne_away",
            ),
            models.CheckConstraint(
                condition=~models.Q(status="FINISHED") | models.Q(finished_at__isnull=False),
                name="match_finished_at_required",
            ),
            models.CheckConstraint(
                condition=models.Q(home_shootout_score__isnull=True, away_shootout_score__isnull=True)
                | models.Q(
                    home_shootout_score__isnull=False,
                    away_shootout_score__isnull=False,
                    shootout_enabled=True,
                ),
                name="match_shootout_scores_together",
            ),
            # Exactly one of group/knockout_tie when stage is set; both NULL
            # when stage is NULL (plain league match or friendly).
            models.CheckConstraint(
                condition=(
                    models.Q(stage__isnull=True, group__isnull=True, knockout_tie__isnull=True)
                    | models.Q(stage__isnull=False, group__isnull=False, knockout_tie__isnull=True)
                    | models.Q(stage__isnull=False, group__isnull=True, knockout_tie__isnull=False)
                ),
                name="match_stage_group_tie_mutually_exclusive",
            ),
            models.CheckConstraint(
                condition=models.Q(leg_number__isnull=True) | models.Q(leg_number__in=[1, 2]),
                name="match_leg_number_1_or_2",
            ),
        ]
        indexes = [
            models.Index(fields=["competition", "scheduled_at"], name="match_competition_sched_idx"),
            models.Index(fields=["sport", "scheduled_at"], name="match_sport_sched_idx"),
            models.Index(fields=["status"], name="match_status_idx"),
        ]

    def __str__(self):
        return f"{self.home_team} vs {self.away_team} ({self.scheduled_at:%Y-%m-%d %H:%M})"

    @property
    def winner(self):
        """Derived: higher score, then higher shootout score. None if level."""
        if self.status != self.Status.FINISHED:
            return None
        if self.home_score != self.away_score:
            return self.home_team if self.home_score > self.away_score else self.away_team
        if self.home_shootout_score is not None and self.home_shootout_score != self.away_shootout_score:
            return (
                self.home_team
                if self.home_shootout_score > self.away_shootout_score
                else self.away_team
            )
        return None


class MatchClock(models.Model):
    """
    Live clock for FULL_LIVE matches only (Data Model v2 section 4.14).
    elapsed = accumulated_seconds + (now - last_started_at) while running.
    clock_direction only changes how the value is displayed.
    """

    match = models.OneToOneField(
        Match, on_delete=models.CASCADE, primary_key=True, related_name="clock"
    )
    current_period = models.PositiveSmallIntegerField(default=1)
    is_running = models.BooleanField(default=False)
    accumulated_seconds = models.PositiveIntegerField(default=0)
    last_started_at = models.DateTimeField(null=True, blank=True)
    added_time_seconds = models.PositiveIntegerField(default=0)  # football stoppage time
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["match"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(current_period__gte=1), name="clock_period_gte_1"
            ),
            models.CheckConstraint(
                condition=models.Q(is_running=False) | models.Q(last_started_at__isnull=False),
                name="clock_running_needs_start_time",
            ),
        ]

    def __str__(self):
        return f"Clock for match #{self.match_id} - period {self.current_period}"

    def elapsed_seconds(self, now=None):
        elapsed = self.accumulated_seconds
        if self.is_running and self.last_started_at:
            now = now or timezone.now()
            elapsed += int((now - self.last_started_at).total_seconds())
        return elapsed

    @property
    def is_extra_time(self):
        return self.current_period > self.match.period_count

    def current_period_length(self):
        if self.is_extra_time:
            return self.match.extra_time_period_length_seconds or 0
        return self.match.period_length_seconds

    def display_seconds(self, now=None):
        """UP = elapsed time; DOWN = time remaining in the period."""
        elapsed = self.elapsed_seconds(now)
        if self.match.sport.clock_direction == "DOWN":
            return max(self.current_period_length() - elapsed, 0)
        return elapsed


class MatchReporter(models.Model):
    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name="reporters")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="assigned_matches"
    )
    assigned_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    assigned_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("match", "user")
        ordering = ["assigned_at"]

    def __str__(self):
        return f"{self.user} on match #{self.match_id}"


class LineupEntry(TimeStampedModel):
    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name="lineups")
    team = models.ForeignKey("teams.Team", on_delete=models.PROTECT, related_name="lineup_entries")
    player = models.ForeignKey(
        "teams.Player", on_delete=models.PROTECT, related_name="match_appearances"
    )
    position = models.ForeignKey(
        "sports.Position", on_delete=models.PROTECT, null=True, blank=True
    )
    jersey_number = models.SmallIntegerField(null=True, blank=True)  # snapshot
    is_starter = models.BooleanField()

    class Meta:
        verbose_name_plural = "Lineup entries"
        unique_together = ("match", "player")
        ordering = ["match", "team", "-is_starter", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(jersey_number__isnull=True)
                | models.Q(jersey_number__gte=0, jersey_number__lte=99),
                name="lineup_jersey_0_99",
            )
        ]
        indexes = [models.Index(fields=["match", "team"], name="lineup_match_team_idx")]

    def __str__(self):
        role = "Starter" if self.is_starter else "Substitute"
        return f"{self.player} ({self.team}) - {role}"


class MatchEvent(models.Model):
    """
    A logged event. Never hard-deleted: voided instead, so scores and stats
    recalculate correctly and the audit trail holds. period and clock_seconds
    are NULL only for shootout kicks; clock_seconds beyond the period length is
    stoppage time (shown as 45+n).
    """

    match = models.ForeignKey(Match, on_delete=models.CASCADE, related_name="events")
    event_type = models.ForeignKey("sports.EventType", on_delete=models.PROTECT)
    # Acting team; for an own goal, the team that conceded it.
    team = models.ForeignKey("teams.Team", on_delete=models.PROTECT)
    player = models.ForeignKey(
        "teams.Player", on_delete=models.PROTECT, null=True, blank=True, related_name="events"
    )
    # Assist provider, or the player coming on for a substitution.
    related_player = models.ForeignKey(
        "teams.Player", on_delete=models.PROTECT, null=True, blank=True,
        related_name="related_events",
    )
    period = models.PositiveSmallIntegerField(null=True, blank=True)
    clock_seconds = models.PositiveIntegerField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    is_voided = models.BooleanField(default=False)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True,
        related_name="+",
    )
    voided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["period", "clock_seconds", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(period__isnull=True, clock_seconds__isnull=True)
                | models.Q(period__isnull=False, clock_seconds__isnull=False),
                name="event_period_and_clock_together",
            ),
            models.CheckConstraint(
                condition=models.Q(period__isnull=True) | models.Q(period__gte=1),
                name="event_period_gte_1",
            ),
            models.CheckConstraint(
                condition=models.Q(is_voided=False)
                | models.Q(voided_by__isnull=False, voided_at__isnull=False),
                name="event_void_needs_who_and_when",
            ),
        ]
        indexes = [
            models.Index(fields=["match", "period", "clock_seconds"], name="event_timeline_idx"),
            models.Index(
                fields=["player", "event_type"],
                condition=models.Q(is_voided=False),
                name="event_player_stats_idx",
            ),
            models.Index(
                fields=["team", "event_type"],
                condition=models.Q(is_voided=False),
                name="event_team_stats_idx",
            ),
        ]

    def __str__(self):
        status = "[VOIDED] " if self.is_voided else ""
        who = f" by {self.player}" if self.player_id else ""
        return f"{status}{self.event_type.name}{who}"
