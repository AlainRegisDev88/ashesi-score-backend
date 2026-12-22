"""Minutes played, sendings-off in lineups, basketball +/- and clean sheets."""

import pytest
from django.utils import timezone

from conftest import et, make_match, make_team
from matches.models import LineupEntry, MatchEvent, MatchReporter
from sports.models import Position

pytestmark = pytest.mark.django_db


def lineup(match, team, starters, bench, positions=None):
    for i, p in enumerate(team.roster[:starters + bench]):
        code = positions[i] if positions and i < len(positions) else None
        pos = Position.objects.get(sport=team.sport, code=code) if code else None
        LineupEntry.objects.create(match=match, team=team, player=p, is_starter=i < starters,
                                   position=pos)


def finish(match):
    match.status, match.finished_at = "FINISHED", timezone.now()
    match.save()


def event(match, user, sport, code, team, player=None, related=None, period=1, seconds=0):
    return MatchEvent.objects.create(match=match, event_type=et(sport, code), team=team,
                                     player=player, related_player=related, period=period,
                                     clock_seconds=seconds, created_by=user)


@pytest.fixture
def fb_match(teams, venue, fb_admin, fb_reporter, league):
    m = make_match(teams[0], teams[1], venue, fb_admin, league, status="LIVE")
    MatchReporter.objects.create(match=m, user=fb_reporter, assigned_by=fb_admin)
    shape = ["GK", "DF", "DF", "DF", "DF", "MF", "MF", "MF", "FW", "FW", "FW"]
    for t in teams[:2]:
        lineup(m, t, 11, 3, shape)
    return m


def test_minutes_formation_and_sending_off_in_lineups(api, fb_match, fb_admin, football, teams):
    lions = teams[0]
    star, sub_in, carded = lions.roster[9], lions.roster[11], lions.roster[4]
    event(fb_match, fb_admin, football, "SUBSTITUTION", lions, star, sub_in, period=2, seconds=1200)
    event(fb_match, fb_admin, football, "YELLOW_CARD", lions, carded, period=1, seconds=600)
    event(fb_match, fb_admin, football, "YELLOW_CARD", lions, carded, period=1, seconds=1800)
    finish(fb_match)

    home = api().get(f"/api/v1/matches/{fb_match.id}/lineups/").data["home"]
    assert home["formation"] == "4-3-3"
    rows = {r["player"]["id"]: r for r in home["starters"] + home["bench"]}
    assert rows[star.id]["minutes"] == 65
    assert rows[star.id]["subbed_off"] == "66'"
    assert rows[sub_in.id]["minutes"] == 25 and rows[sub_in.id]["subbed_on"] == "66'"
    assert rows[carded.id]["sent_off"] and rows[carded.id]["minutes"] == 30
    assert rows[lions.roster[0].id]["minutes"] == 90
    assert rows[lions.roster[12].id]["minutes"] is None or rows[lions.roster[12].id]["minutes"] == 0


def test_season_stats_minutes_and_clean_sheet(api, fb_match, fb_admin, football, teams):
    lions, eagles = teams[0], teams[1]
    keeper, carded = lions.roster[0], lions.roster[4]
    event(fb_match, fb_admin, football, "RED_CARD", lions, carded, period=2, seconds=300)
    event(fb_match, fb_admin, football, "GOAL", lions, lions.roster[9], period=1, seconds=60)
    event(fb_match, fb_admin, football, "SHOT_OFF_TARGET", lions, lions.roster[9], period=1)
    event(fb_match, fb_admin, football, "SAVE", eagles, eagles.roster[0], period=1, seconds=90)
    finish(fb_match)

    k = api().get(f"/api/v1/players/{keeper.slug}/stats/").data
    assert k["minutes_played"] == 90 and k["starts"] == 1 and k["clean_sheets"] == 1
    c = api().get(f"/api/v1/players/{carded.slug}/stats/").data
    assert c["minutes_played"] == 50 and c["by_event_type"] == {"RED_CARD": 1}
    other = api().get(f"/api/v1/players/{eagles.roster[0].slug}/stats/").data
    assert other["clean_sheets"] == 0 and other["by_event_type"] == {"SAVE": 1}
    s = api().get(f"/api/v1/players/{lions.roster[9].slug}/stats/").data
    assert s["by_event_type"] == {"GOAL": 1, "SHOT_OFF_TARGET": 1}
    team = api().get(f"/api/v1/teams/{lions.slug}/stats/").data
    assert team["by_event_type_against"]["SAVE"] == 1


def test_basketball_plus_minus_and_assists(api, basketball, bb_admin, superadmin, venue):
    home = make_team(basketball, "Hoopers", superadmin, players=7)
    away = make_team(basketball, "Dunkers", superadmin, players=7)
    m = make_match(home, away, venue, bb_admin, status="LIVE")
    lineup(m, home, 5, 2)
    lineup(m, away, 5, 2)
    a, b = home.roster[0], home.roster[5]
    event(m, bb_admin, basketball, "POINTS_3", home, a, home.roster[1], period=1, seconds=60)
    event(m, bb_admin, basketball, "SUBSTITUTION", home, a, b, period=1, seconds=120)
    event(m, bb_admin, basketball, "POINTS_2", away, away.roster[0], period=1, seconds=200)
    finish(m)
    sa = api().get(f"/api/v1/players/{a.slug}/stats/").data
    sb = api().get(f"/api/v1/players/{b.slug}/stats/").data
    assert sa["plus_minus"] == 3 and sb["plus_minus"] == -2
    assert sa["minutes_played"] == 2 and sb["minutes_played"] == 40 - 2
    assist = api().get(f"/api/v1/players/{home.roster[1].slug}/stats/").data
    assert assist["assists"] == 1 and assist["assists_by_type"] == {"POINTS_3": 1}
