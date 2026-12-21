from django.db import models

from core.models import TimeStampedModel
from sports.models import MatchRulesMixin, Sport, rules_constraints


class Competition(MatchRulesMixin, TimeStampedModel):
    """A league or cup. Points and rules are copied from the Sport when created."""

    class CompetitionType(models.TextChoices):
        LEAGUE = "LEAGUE", "League"
        CUP = "CUP", "Cup"

    class Status(models.TextChoices):
        UPCOMING = "UPCOMING", "Upcoming"
        ONGOING = "ONGOING", "Ongoing"
        COMPLETED = "COMPLETED", "Completed"

    sport = models.ForeignKey(Sport, on_delete=models.PROTECT, related_name="competitions")
    name = models.CharField(max_length=100)
    competition_type = models.CharField(
        max_length=6, choices=CompetitionType.choices, default=CompetitionType.LEAGUE
    )
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.UPCOMING)
    start_date = models.DateField()
    end_date = models.DateField()
    points_for_win = models.SmallIntegerField(default=3)
    points_for_draw = models.SmallIntegerField(null=True, blank=True, default=1)

    class Meta:
        unique_together = ("sport", "name")
        ordering = ["-start_date", "name"]
        constraints = rules_constraints("competition") + [
            models.CheckConstraint(
                condition=models.Q(end_date__gte=models.F("start_date")),
                name="competition_end_date_gte_start",
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.sport.name})"


class CompetitionTeam(TimeStampedModel):
    competition = models.ForeignKey(
        Competition, on_delete=models.CASCADE, related_name="competition_teams"
    )
    team = models.ForeignKey(
        "teams.Team", on_delete=models.PROTECT, related_name="registered_competitions"
    )

    class Meta:
        unique_together = ("competition", "team")
        ordering = ["id"]

    def __str__(self):
        return f"{self.team.name} in {self.competition.name}"


class RankingRule(TimeStampedModel):
    """
    One tie-break criterion. A row belongs either to a Sport (a template that
    new competitions are seeded from) or to a Competition, never both.
    """

    class Criterion(models.TextChoices):
        POINTS = "POINTS", "Points"
        WINS = "WINS", "Wins"
        SCORE_DIFFERENCE = "SCORE_DIFFERENCE", "Score difference"
        SCORE_FOR = "SCORE_FOR", "Score for"
        SCORE_AGAINST = "SCORE_AGAINST", "Score against (lower is better)"
        HEAD_TO_HEAD_POINTS = "HEAD_TO_HEAD_POINTS", "Head-to-head points"
        HEAD_TO_HEAD_SCORE_DIFFERENCE = (
            "HEAD_TO_HEAD_SCORE_DIFFERENCE",
            "Head-to-head score difference",
        )
        HEAD_TO_HEAD_SCORE_FOR = "HEAD_TO_HEAD_SCORE_FOR", "Head-to-head score for"

    sport = models.ForeignKey(
        Sport, on_delete=models.CASCADE, null=True, blank=True, related_name="ranking_rules"
    )
    competition = models.ForeignKey(
        Competition,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="ranking_rules",
    )
    priority = models.PositiveSmallIntegerField()
    criterion = models.CharField(max_length=40, choices=Criterion.choices)

    class Meta:
        ordering = ["priority"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(sport__isnull=False, competition__isnull=True)
                | models.Q(sport__isnull=True, competition__isnull=False),
                name="ranking_rule_sport_xor_competition",
            ),
            models.CheckConstraint(
                condition=models.Q(priority__gte=1), name="ranking_rule_priority_gte_1"
            ),
            models.UniqueConstraint(
                fields=["competition", "priority"],
                condition=models.Q(competition__isnull=False),
                name="ranking_rule_unique_competition_priority",
            ),
            models.UniqueConstraint(
                fields=["sport", "priority"],
                condition=models.Q(sport__isnull=False),
                name="ranking_rule_unique_sport_priority",
            ),
        ]

    def __str__(self):
        owner = self.competition or self.sport
        return f"{owner} #{self.priority}: {self.get_criterion_display()}"


class CompetitionStage(TimeStampedModel):
    class StageType(models.TextChoices):
        GROUP = "GROUP", "Group"
        KNOCKOUT = "KNOCKOUT", "Knockout"

    competition = models.ForeignKey(Competition, on_delete=models.CASCADE, related_name="stages")
    name = models.CharField(max_length=50)  # e.g. "Group Stage", "Quarter-final", "Final"
    stage_type = models.CharField(max_length=9, choices=StageType.choices)
    sequence = models.PositiveSmallIntegerField()
    two_legged = models.BooleanField(default=False)

    class Meta:
        unique_together = (("competition", "sequence"), ("competition", "name"))
        ordering = ["sequence"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(sequence__gte=1), name="stage_sequence_gte_1"
            ),
            models.CheckConstraint(
                condition=models.Q(two_legged=False) | models.Q(stage_type="KNOCKOUT"),
                name="stage_two_legged_knockout_only",
            ),
        ]

    def __str__(self):
        return f"{self.competition.name} - {self.name}"


class StageGroup(TimeStampedModel):
    stage = models.ForeignKey(CompetitionStage, on_delete=models.CASCADE, related_name="groups")
    name = models.CharField(max_length=20)  # e.g. "Group A"

    class Meta:
        unique_together = ("stage", "name")
        ordering = ["name"]

    def __str__(self):
        return f"{self.stage.name} - {self.name}"


class StageGroupTeam(TimeStampedModel):
    group = models.ForeignKey(StageGroup, on_delete=models.CASCADE, related_name="group_teams")
    team = models.ForeignKey("teams.Team", on_delete=models.PROTECT, related_name="group_stages")

    class Meta:
        unique_together = ("group", "team")
        ordering = ["id"]

    def __str__(self):
        return f"{self.team.name} in {self.group}"


class KnockoutTie(TimeStampedModel):
    class AdvancesToSlot(models.TextChoices):
        HOME = "HOME", "Home"
        AWAY = "AWAY", "Away"

    stage = models.ForeignKey(
        CompetitionStage, on_delete=models.CASCADE, related_name="knockout_ties"
    )
    slot = models.PositiveSmallIntegerField()
    home_team = models.ForeignKey(
        "teams.Team", on_delete=models.PROTECT, null=True, blank=True,
        related_name="knockout_home_ties",
    )
    away_team = models.ForeignKey(
        "teams.Team", on_delete=models.PROTECT, null=True, blank=True,
        related_name="knockout_away_ties",
    )
    winner_team = models.ForeignKey(
        "teams.Team", on_delete=models.PROTECT, null=True, blank=True,
        related_name="knockout_wins",
    )
    advances_to_tie = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="previous_ties"
    )
    advances_to_slot = models.CharField(
        max_length=4, choices=AdvancesToSlot.choices, null=True, blank=True
    )

    class Meta:
        unique_together = ("stage", "slot")
        ordering = ["slot"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(slot__gte=1), name="knockout_tie_slot_gte_1"
            ),
            models.CheckConstraint(
                condition=models.Q(advances_to_tie__isnull=True)
                | models.Q(advances_to_slot__isnull=False),
                name="advances_to_slot_required",
            ),
        ]

    def __str__(self):
        return f"{self.stage.name} - Tie #{self.slot}"
