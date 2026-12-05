import datetime as dt

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import User
from competitions.models import Competition, CompetitionTeam
from matches.models import Match, Venue
from sports.models import EventType, Position, Sport
from teams.models import Player, SquadMembership, Team

PASSWORD = "Str0ng-pass-123"


@pytest.fixture(autouse=True)
def clear_cache():
    """Throttle counters live in the cache; start every test fresh."""
    from django.core.cache import cache

    cache.clear()


@pytest.fixture
def football(db):
    return Sport.objects.get(slug="football")


@pytest.fixture
def basketball(db):
    return Sport.objects.get(slug="basketball")


def make_user(email, role, sport=None):
    return User.objects.create_user(email=email, password=PASSWORD, role=role, sport=sport,
                                    first_name=email.split("@")[0], last_name="Test")


@pytest.fixture
def superadmin(db):
    return make_user("super@ashesi.test", "SUPER_ADMIN")


@pytest.fixture
def fb_admin(football):
    return make_user("fbadmin@ashesi.test", "ADMIN", football)


@pytest.fixture
def fb_reporter(football):
    return make_user("fbrep@ashesi.test", "REPORTER", football)


@pytest.fixture
def bb_admin(basketball):
    return make_user("bbadmin@ashesi.test", "ADMIN", basketball)


def client_for(user=None):
    client = APIClient()
    if user is not None:
        client.force_authenticate(user)
    return client


@pytest.fixture
def api():
    return client_for


def et(sport, code):
    return EventType.objects.get(sport=sport, code=code)


def make_team(sport, name, superadmin, players=11, start=dt.date(2026, 1, 1)):
    team = Team.objects.create(sport=sport, name=name, short_name=name[:3].upper(),
                               slug=name.lower().replace(" ", "-"))
    positions = list(Position.objects.filter(sport=sport))
    roster = []
    for i in range(players):
        p = Player.objects.create(first_name=f"{name[:3]}{i}", last_name=name,
                                  slug=f"{team.slug}-p{i}")
        SquadMembership.objects.create(player=p, team=team, sport=sport,
                                       position=positions[i % len(positions)],
                                       jersey_number=i + 1, start_date=start, created_by=superadmin)
        roster.append(p)
    team.roster = roster
    return team


@pytest.fixture
def teams(football, superadmin):
    return [make_team(football, n, superadmin, players=14) for n in ("Lions", "Eagles", "Sharks", "Bulls")]


@pytest.fixture
def venue(db):
    return Venue.objects.create(name="Ashesi Pitch", slug="ashesi-pitch", capacity=500)


@pytest.fixture
def league(football, teams):
    comp = Competition.objects.create(
        sport=football, name="Ashesi League 2026", competition_type="LEAGUE",
        start_date=dt.date(2026, 1, 1), end_date=dt.date(2026, 12, 31),
        points_for_win=3, points_for_draw=1, **football.rules_dict())
    for t in teams:
        CompetitionTeam.objects.create(competition=comp, team=t)
    from competitions.models import RankingRule
    for r in RankingRule.objects.filter(sport=football):
        RankingRule.objects.create(competition=comp, priority=r.priority, criterion=r.criterion)
    return comp


def make_match(home, away, venue, user, competition=None, status="SCHEDULED", when=None, **rules):
    sport = home.sport
    source = competition or sport
    data = source.rules_dict()
    data.update(rules)
    return Match.objects.create(
        sport=sport, competition=competition, home_team=home, away_team=away, venue=venue,
        scheduled_at=when or timezone.make_aware(dt.datetime(2026, 6, 1, 15, 0)),
        status=status, created_by=user, **data)


def finished(home, away, venue, user, competition, hs, as_, when=None, **kw):
    m = make_match(home, away, venue, user, competition, when=when, **kw)
    m.status = "FINISHED"
    m.home_score, m.away_score = hs, as_
    m.started_at = m.finished_at = timezone.now()
    m.save()
    return m
