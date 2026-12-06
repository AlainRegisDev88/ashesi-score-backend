from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateRangeField, RangeOperators
from django.db import models
from django.db.models import Func, Q

from core.models import TimeStampedModel


class Team(TimeStampedModel):
    sport = models.ForeignKey("sports.Sport", on_delete=models.PROTECT, related_name="teams")
    name = models.CharField(max_length=100)
    short_name = models.CharField(max_length=10)
    slug = models.SlugField(max_length=120, unique=True)
    logo = models.CharField(max_length=255, null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.UniqueConstraint(fields=["sport", "name"], name="team_unique_name_per_sport")
        ]

    def __str__(self):
        return self.name


class Manager(TimeStampedModel):
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    photo = models.CharField(max_length=255, null=True, blank=True)
    team = models.OneToOneField(
        Team, on_delete=models.PROTECT, null=True, blank=True, related_name="manager"
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["last_name", "first_name"]

    def __str__(self):
        return f"{self.first_name} {self.last_name}"


class Player(TimeStampedModel):
    """Team-independent identity. Players are students: no DOB, ID or contact details."""

    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=120, unique=True)
    photo = models.CharField(max_length=255, null=True, blank=True)
    is_active = models.BooleanField(default=True)  # False = graduated / retired

    class Meta:
        ordering = ["last_name", "first_name"]

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}"

    def __str__(self):
        return self.full_name


class DateRange(Func):
    function = "daterange"
    output_field = DateRangeField()


class SquadMembership(TimeStampedModel):
    """One row per stint. A transfer closes the open row and opens a new one."""

    player = models.ForeignKey(Player, on_delete=models.PROTECT, related_name="squad_memberships")
    team = models.ForeignKey(Team, on_delete=models.PROTECT, related_name="squad_memberships")
    sport = models.ForeignKey(
        "sports.Sport", on_delete=models.PROTECT, related_name="squad_memberships"
    )  # denormalised from team, for the constraints below
    position = models.ForeignKey(
        "sports.Position", on_delete=models.PROTECT, related_name="squad_memberships"
    )
    jersey_number = models.SmallIntegerField(null=True, blank=True)
    start_date = models.DateField()
    end_date = models.DateField(null=True, blank=True)  # NULL = current
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)

    class Meta:
        ordering = ["-start_date"]
        indexes = [
            models.Index(fields=["team"], condition=Q(end_date__isnull=True),
                         name="squad_current_by_team"),
            models.Index(fields=["player", "start_date"], name="squad_player_career"),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(end_date__isnull=True) | Q(end_date__gt=models.F("start_date")),
                name="membership_end_after_start",
            ),
            models.CheckConstraint(
                condition=Q(jersey_number__isnull=True)
                | Q(jersey_number__gte=0, jersey_number__lte=99),
                name="membership_jersey_0_99",
            ),
            models.UniqueConstraint(
                fields=["player", "sport"], condition=Q(end_date__isnull=True),
                name="membership_one_current_team_per_sport",
            ),
            models.UniqueConstraint(
                fields=["team", "jersey_number"],
                condition=Q(end_date__isnull=True, jersey_number__isnull=False),
                name="membership_unique_current_jersey",
            ),
            ExclusionConstraint(
                name="membership_no_overlapping_stints",
                expressions=[
                    ("player", RangeOperators.EQUAL),
                    ("sport", RangeOperators.EQUAL),
                    (DateRange("start_date", "end_date", models.Value("[)")),
                     RangeOperators.OVERLAPS),
                ],
            ),
        ]

    def covers(self, day):
        return self.start_date <= day and (self.end_date is None or day < self.end_date)

    def __str__(self):
        return f"{self.player} at {self.team} ({self.start_date} - {self.end_date or 'present'})"
