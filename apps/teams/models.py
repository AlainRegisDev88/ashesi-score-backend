from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateRangeField, RangeOperators
from django.db import models

from core.models import TimeStampedModel
from sports.models import Sport


class DateRange(models.Func):
    """SQL daterange(start, end, '[)') used by the no-overlap constraint."""

    function = "DATERANGE"
    output_field = DateRangeField()


class Team(TimeStampedModel):
    sport = models.ForeignKey(Sport, on_delete=models.PROTECT, related_name="teams")
    name = models.CharField(max_length=100)
    short_name = models.CharField(max_length=10)
    slug = models.SlugField(max_length=120, unique=True)
    logo = models.CharField(max_length=255, null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        unique_together = ("sport", "name")
        ordering = ["name"]

    def __str__(self):
        return self.name


class Manager(TimeStampedModel):
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    photo = models.CharField(max_length=255, null=True, blank=True)
    # One manager per team.
    team = models.OneToOneField(
        Team, on_delete=models.PROTECT, null=True, blank=True, related_name="manager"
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["last_name", "first_name"]

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"

    def __str__(self):
        return self.full_name


class Player(TimeStampedModel):
    """Team-independent identity. Players are students: store no personal data."""

    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=120, unique=True)
    photo = models.CharField(max_length=255, null=True, blank=True)
    is_active = models.BooleanField(default=True)  # False = graduated/retired

    class Meta:
        ordering = ["last_name", "first_name"]

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"

    def __str__(self):
        return self.full_name


class SquadMembershipQuerySet(models.QuerySet):
    def current(self):
        return self.filter(end_date__isnull=True)

    def covering(self, day):
        """Stints active on the given date (end_date is exclusive)."""
        return self.filter(start_date__lte=day).filter(
            models.Q(end_date__isnull=True) | models.Q(end_date__gt=day)
        )


class SquadMembership(TimeStampedModel):
    """
    One row per stint of a player at a team. A transfer closes the open row
    (sets end_date) and opens a new one.
    """

    player = models.ForeignKey(Player, on_delete=models.PROTECT, related_name="squad_memberships")
    team = models.ForeignKey(Team, on_delete=models.PROTECT, related_name="squad_memberships")
    sport = models.ForeignKey(Sport, on_delete=models.PROTECT, related_name="squad_memberships")
    position = models.ForeignKey(
        "sports.Position", on_delete=models.PROTECT, related_name="squad_memberships"
    )
    jersey_number = models.SmallIntegerField(null=True, blank=True)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)  # NULL = current
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+"
    )

    objects = SquadMembershipQuerySet.as_manager()

    class Meta:
        ordering = ["-start_date", "id"]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(end_date__isnull=True)
                | models.Q(end_date__gt=models.F("start_date")),
                name="membership_end_date_gt_start",
            ),
            models.CheckConstraint(
                condition=models.Q(jersey_number__isnull=True)
                | models.Q(jersey_number__gte=0, jersey_number__lte=99),
                name="membership_jersey_0_99",
            ),
            # One current team per sport per player.
            models.UniqueConstraint(
                fields=["player", "sport"],
                condition=models.Q(end_date__isnull=True),
                name="membership_one_current_team_per_sport",
            ),
            # No two current squad members share a jersey number.
            models.UniqueConstraint(
                fields=["team", "jersey_number"],
                condition=models.Q(end_date__isnull=True, jersey_number__isnull=False),
                name="membership_unique_current_jersey",
            ),
            # No overlapping stints for a player within a sport (needs btree_gist).
            ExclusionConstraint(
                name="membership_no_overlapping_stints",
                expressions=[
                    ("player", RangeOperators.EQUAL),
                    ("sport", RangeOperators.EQUAL),
                    (
                        DateRange("start_date", "end_date", models.Value("[)")),
                        RangeOperators.OVERLAPS,
                    ),
                ],
            ),
        ]
        indexes = [
            models.Index(
                fields=["team"],
                condition=models.Q(end_date__isnull=True),
                name="membership_current_squad_idx",
            ),
            models.Index(fields=["player", "start_date"], name="membership_career_idx"),
        ]

    def __str__(self):
        return f"{self.player} at {self.team} ({self.start_date} - {self.end_date or 'Present'})"
