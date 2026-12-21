import datetime

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from competitions.models import Competition, CompetitionTeam, RankingRule
from matches.models import Match, Venue
from sports.models import EventType, Position, Sport
from teams.models import Player, SquadMembership, Team


@pytest.fixture
def api():
    return APIClient()


@pytest.fixture
def football(db):
    sport = Sport.objects.create(
        name="Football", slug="football", period_label="Half", starters_count=11,
        period_count=2, period_length_seconds=2700, has_stoppage_time=True,
        extra_time_enabled=True, extra_time_period_length_seconds=900,
        extra_time_max_periods=2, shootout_enabled=True,
    )
    for priority, criterion in enumerate(["POINTS", "SCORE_DIFFERENCE", "SCORE_FOR"], start=1):
        RankingRule.objects.create(sport=sport, priority=priority, criterion=criterion)
    return sport


@pytest.fixture
def event_types(football):
    make = lambda **kw: EventType.objects.create(sport=football, **kw)  # noqa: E731
    return {
        "goal": make(code="GOAL", name="Goal", points=1, related_player_role="ASSIST"),
        "own_goal": make(code="OWN_GOAL", name="Own goal", points=1, credits_opponent=True),
        "yellow": make(code="YELLOW_CARD", name="Yellow card"),
        "sub": make(code="SUBSTITUTION", name="Substitution", related_player_role="PLAYER_IN"),
        "shootout_scored": make(code="SHOOTOUT_SCORED", name="Shootout scored", points=1, is_shootout=True),
    }


@pytest.fixture
def super_admin(db):
    return User.objects.create_superuser(email="super@example.com", password="pass-12345-word")


@pytest.fixture
def reporter(football):
    return User.objects.create_user(
        email="reporter@example.com", password="pass-12345-word", role="REPORTER", sport=football
    )


@pytest.fixture
def admin_client(api, super_admin):
    api.force_authenticate(super_admin)
    return api


@pytest.fixture
def teams(football):
    return (
        Team.objects.create(sport=football, name="Kasapreko", short_name="KAS", slug="kasapreko"),
        Team.objects.create(sport=football, name="Highlanders", short_name="HIG", slug="highlanders"),
    )


@pytest.fixture
def players(football, teams, super_admin):
    position = Position.objects.create(sport=football, code="FW", name="Forward")
    result = {}
    for team in teams:
        for n in range(2):
            player = Player.objects.create(
                first_name=f"{team.short_name}{n}", last_name="Player", slug=f"{team.slug}-{n}"
            )
            SquadMembership.objects.create(
                player=player, team=team, sport=football, position=position,
                jersey_number=n + 1, start_date=datetime.date(2026, 1, 1), created_by=super_admin,
            )
            result.setdefault(team.pk, []).append(player)
    return result


@pytest.fixture
def competition(football, teams):
    comp = Competition.objects.create(
        sport=football, name="Ashesi League 2026/27", start_date=datetime.date(2026, 9, 1),
        end_date=datetime.date(2027, 5, 1),
    )
    for team in teams:
        CompetitionTeam.objects.create(competition=comp, team=team)
    return comp


@pytest.fixture
def venue(db):
    return Venue.objects.create(name="Ashesi Astroturf", slug="ashesi-astroturf")


@pytest.fixture
def match(football, competition, teams, venue, super_admin):
    return Match.objects.create(
        sport=football, competition=competition, home_team=teams[0], away_team=teams[1],
        venue=venue, scheduled_at=timezone.now(), created_by=super_admin, shootout_enabled=True,
    )


@pytest.fixture
def basketball(db):
    return Sport.objects.create(
        name="Basketball", slug="basketball", clock_direction="DOWN", period_label="Quarter",
        starters_count=5, points_for_win=2, points_for_draw=None, period_count=4,
        period_length_seconds=600, extra_time_enabled=True, extra_time_period_length_seconds=300,
    )


@pytest.fixture
def football_admin(football):
    return User.objects.create_user(
        email="admin@example.com", password="pass-12345-word", role="ADMIN", sport=football
    )


@pytest.fixture
def basketball_admin(basketball):
    return User.objects.create_user(
        email="bball-admin@example.com", password="pass-12345-word", role="ADMIN", sport=basketball
    )


@pytest.fixture
def client_for(db):
    """client_for(user) -> an APIClient logged in as that user (None = public)."""

    def make(user=None):
        client = APIClient()
        if user is not None:
            client.force_authenticate(user)
        return client

    return make
