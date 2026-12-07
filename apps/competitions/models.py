from django.db import models
from django.db.models import F, Q

from core.models import TimeStampedModel
from sports.models import MatchRulesMixin, rules_constraints


class Competition(MatchRulesMixin, TimeStampedModel):
    """A league or cup (replaces Season). Matches with no competition are friendlies."""

    class CompetitionType(models.TextChoices):
        LEAGUE = "LEAGUE", "League"
        CUP = "CUP", "Cup"

    class Status(models.TextChoices):
        UPCOMING = "UPCOMING", "Upcoming"
        ONGOING = "ONGOING", "Ongoing"
        COMPLETED = "COMPLETED", "Completed"

    sport = models.ForeignKey("sports.Sport", on_delete=models.PROTECT, related_name="competitions")
    name = models.CharField(max_length=100)
    competition_type = models.CharField(max_length=6, choices=CompetitionType.choices)
    description = models.TextField(blank=True, default="")
    logo = models.CharField(max_length=255, null=True, blank=True)
    start_date = models.DateField()
    end_date = models.DateField()
    status = models.CharField(max_length=9, choices=Status.choices, default=Status.UPCOMING)
    points_for_win = models.SmallIntegerField()
    points_for_draw = models.SmallIntegerField(null=True, blank=True)
    points_for_narrow_win = models.SmallIntegerField(null=True, blank=True)
    points_for_narrow_loss = models.SmallIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["-start_date", "name"]
        constraints = rules_constraints("competition") + [
            models.UniqueConstraint(fields=["sport", "name"], name="competition_unique_name"),
            models.CheckConstraint(
                condition=Q(end_date__gte=F("start_date")), name="competition_end_after_start"
            ),
        ]

    def __str__(self):
        return f"{self.name} ({self.sport.name})"


class CompetitionTeam(models.Model):
    competition = models.ForeignKey(
        Competition, on_delete=models.CASCADE, related_name="competition_teams"
    )
    team = models.ForeignKey("teams.Team", on_delete=models.PROTECT, related_name="competitions")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["competition", "team"], name="competition_team_unique")
        ]

    def __str__(self):
        return f"{self.team} in {self.competition}"


class RankingRule(models.Model):
    """Ordered tie-break list. A row belongs to a sport (template) OR a competition."""

    class Criterion(models.TextChoices):
        POINTS = "POINTS", "Points"
        WINS = "WINS", "Wins"
        SCORE_DIFFERENCE = "SCORE_DIFFERENCE", "Score difference"
        SCORE_FOR = "SCORE_FOR", "Score for"
        SCORE_AGAINST = "SCORE_AGAINST", "Score against (lower is better)"
        HEAD_TO_HEAD_POINTS = "HEAD_TO_HEAD_POINTS", "Head-to-head points"
        HEAD_TO_HEAD_SCORE_DIFFERENCE = (
            "HEAD_TO_HEAD_SCORE_DIFFERENCE", "Head-to-head score difference"
        )
        HEAD_TO_HEAD_SCORE_FOR = "HEAD_TO_HEAD_SCORE_FOR", "Head-to-head score for"
        SET_RATIO = "SET_RATIO", "Set ratio (sets won / sets lost)"
        SET_POINTS_RATIO = "SET_POINTS_RATIO", "Point ratio (points won / points lost in sets)"

    sport = models.ForeignKey(
        "sports.Sport", on_delete=models.CASCADE, null=True, blank=True,
        related_name="ranking_rule_templates",
    )
    competition = models.ForeignKey(
        Competition, on_delete=models.CASCADE, null=True, blank=True, related_name="ranking_rules"
    )
    priority = models.SmallIntegerField()
    criterion = models.CharField(max_length=40, choices=Criterion.choices)

    class Meta:
        ordering = ["priority"]
        constraints = [
            models.CheckConstraint(
                condition=(Q(sport__isnull=False, competition__isnull=True)
                           | Q(sport__isnull=True, competition__isnull=False)),
                name="rankingrule_sport_xor_competition",
            ),
            models.CheckConstraint(condition=Q(priority__gte=1), name="rankingrule_priority_gte_1"),
            models.UniqueConstraint(
                fields=["sport", "priority"], condition=Q(sport__isnull=False),
                name="rankingrule_unique_template_priority",
            ),
            models.UniqueConstraint(
                fields=["competition", "priority"], condition=Q(competition__isnull=False),
                name="rankingrule_unique_competition_priority",
            ),
        ]

    def __str__(self):
        return f"{self.priority}. {self.criterion}"


class CompetitionStage(models.Model):
    class StageType(models.TextChoices):
        GROUP = "GROUP", "Group"
        KNOCKOUT = "KNOCKOUT", "Knockout"

    competition = models.ForeignKey(Competition, on_delete=models.CASCADE, related_name="stages")
    name = models.CharField(max_length=50)
    stage_type = models.CharField(max_length=9, choices=StageType.choices)
    sequence = models.SmallIntegerField()
    two_legged = models.BooleanField(default=False)

    class Meta:
        ordering = ["competition", "sequence"]
        constraints = [
            models.UniqueConstraint(fields=["competition", "sequence"], name="stage_unique_sequence"),
            models.UniqueConstraint(fields=["competition", "name"], name="stage_unique_name"),
            models.CheckConstraint(condition=Q(sequence__gte=1), name="stage_sequence_gte_1"),
            models.CheckConstraint(
                condition=Q(two_legged=False) | Q(stage_type="KNOCKOUT"),
                name="stage_two_legged_knockout_only",
            ),
        ]

    def __str__(self):
        return f"{self.competition.name} - {self.name}"


class StageGroup(models.Model):
    stage = models.ForeignKey(CompetitionStage, on_delete=models.CASCADE, related_name="groups")
    name = models.CharField(max_length=20)

    class Meta:
        ordering = ["stage", "name"]
        constraints = [
            models.UniqueConstraint(fields=["stage", "name"], name="stagegroup_unique_name")
        ]

    def __str__(self):
        return f"{self.stage.name} - {self.name}"


class StageGroupTeam(models.Model):
    group = models.ForeignKey(StageGroup, on_delete=models.CASCADE, related_name="group_teams")
    team = models.ForeignKey("teams.Team", on_delete=models.PROTECT, related_name="stage_groups")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["group", "team"], name="stagegroupteam_unique")
        ]

    def __str__(self):
        return f"{self.team} in {self.group}"


class KnockoutTie(models.Model):
    class Slot(models.TextChoices):
        HOME = "HOME", "Home"
        AWAY = "AWAY", "Away"

    stage = models.ForeignKey(
        CompetitionStage, on_delete=models.CASCADE, related_name="knockout_ties"
    )
    slot = models.SmallIntegerField()
    home_team = models.ForeignKey(
        "teams.Team", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    away_team = models.ForeignKey(
        "teams.Team", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    winner_team = models.ForeignKey(
        "teams.Team", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    advances_to_tie = models.ForeignKey(
        "self", on_delete=models.PROTECT, null=True, blank=True, related_name="feeder_ties"
    )
    advances_to_slot = models.CharField(max_length=4, choices=Slot.choices, null=True, blank=True)

    class Meta:
        ordering = ["stage", "slot"]
        constraints = [
            models.UniqueConstraint(fields=["stage", "slot"], name="tie_unique_slot"),
            models.CheckConstraint(condition=Q(slot__gte=1), name="tie_slot_gte_1"),
            models.CheckConstraint(
                condition=Q(advances_to_tie__isnull=True) | Q(advances_to_slot__isnull=False),
                name="tie_advances_slot_required",
            ),
            models.CheckConstraint(
                condition=Q(home_team__isnull=True) | Q(away_team__isnull=True)
                | ~Q(home_team=F("away_team")),
                name="tie_distinct_teams",
            ),
        ]

    def __str__(self):
        return f"{self.stage.name} - tie #{self.slot}"
