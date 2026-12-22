import datetime as dt

import pytest
from django.utils import timezone

from competitions.models import CompetitionStage, KnockoutTie, StageGroup, StageGroupTeam
from conftest import et, finished, make_match
from matches.models import LineupEntry, MatchEvent

pytestmark = pytest.mark.django_db


def when(day):
    return timezone.make_aware(dt.datetime(2026, 3, day, 15, 0))


def test_league_table_points_and_tiebreaks(api, league, teams, venue, fb_admin):
    lions, eagles, sharks, bulls = teams
    finished(lions, eagles, venue, fb_admin, league, 2, 0, when(1))
    finished(sharks, bulls, venue, fb_admin, league, 1, 1, when(2))
    finished(eagles, sharks, venue, fb_admin, league, 3, 0, when(3))
    finished(bulls, lions, venue, fb_admin, league, 0, 0, when(4))
    make_match(lions, sharks, venue, fb_admin, league)  # not finished: ignored

    r = api().get(f"/api/v1/competitions/{league.id}/standings/")
    assert r.status_code == 200
    table = r.data["tables"][0]
    rows = {row["team"]["slug"]: row for row in table["rows"]}
    assert table["criteria"] == ["POINTS", "SCORE_DIFFERENCE", "SCORE_FOR", "HEAD_TO_HEAD_POINTS"]
    assert rows["lions"]["points"] == 4 and rows["lions"]["position"] == 1
    assert rows["eagles"]["points"] == 3 and rows["eagles"]["score_difference"] == 1
    assert rows["bulls"]["points"] == 2 and rows["bulls"]["position"] == 3
    assert rows["sharks"]["position"] == 4
    assert rows["lions"]["form"] == ["W", "D"]


def test_head_to_head_breaks_a_tie(api, league, teams, venue, fb_admin):
    lions, eagles, sharks, bulls = teams
    league.ranking_rules.all().delete()
    api(fb_admin).put(f"/api/v1/competitions/{league.id}/ranking-rules/",
                      {"criteria": ["POINTS", "HEAD_TO_HEAD_POINTS"]}, format="json")
    # Lions and Eagles both win one, lose one -> level on points; Eagles beat Lions.
    finished(eagles, lions, venue, fb_admin, league, 1, 0, when(1))
    finished(lions, sharks, venue, fb_admin, league, 5, 0, when(2))
    finished(bulls, eagles, venue, fb_admin, league, 1, 0, when(3))
    rows = api().get(f"/api/v1/competitions/{league.id}/standings/").data["tables"][0]["rows"]
    order = [r["team"]["slug"] for r in rows if r["points"] == 3]
    assert order.index("eagles") < order.index("lions")


def test_group_stage_tables(api, fb_admin, teams, venue, football):
    from competitions.models import Competition, CompetitionTeam
    cup = Competition.objects.create(sport=football, name="Cup", competition_type="CUP",
                                     start_date=dt.date(2026, 1, 1), end_date=dt.date(2026, 2, 1),
                                     points_for_win=3, points_for_draw=1, **football.rules_dict())
    for t in teams:
        CompetitionTeam.objects.create(competition=cup, team=t)
    stage = CompetitionStage.objects.create(competition=cup, name="Groups", stage_type="GROUP", sequence=1)
    ga = StageGroup.objects.create(stage=stage, name="Group A")
    gb = StageGroup.objects.create(stage=stage, name="Group B")
    for g, pair in ((ga, teams[:2]), (gb, teams[2:])):
        for t in pair:
            StageGroupTeam.objects.create(group=g, team=t)
    m = finished(teams[0], teams[1], venue, fb_admin, cup, 1, 0, stage=stage, group=ga)
    assert m.group_id == ga.id
    tables = api().get(f"/api/v1/competitions/{cup.id}/standings/").data["tables"]
    assert [t["group"]["name"] for t in tables] == ["Group A", "Group B"]
    assert tables[0]["rows"][0]["team"]["id"] == teams[0].id
    assert all(r["played"] == 0 for r in tables[1]["rows"])


def test_player_stats_and_top_scorers(api, league, teams, venue, fb_admin, fb_reporter, football):
    lions, eagles = teams[0], teams[1]
    m = finished(lions, eagles, venue, fb_admin, league, 2, 1)
    striker, winger, sub = lions.roster[9], lions.roster[8], lions.roster[12]
    for p in lions.roster[:11]:
        LineupEntry.objects.create(match=m, team=lions, player=p, is_starter=True)
    LineupEntry.objects.create(match=m, team=lions, player=sub, is_starter=False)
    mk = lambda code, team, player, rel=None, period=1, cs=0, voided=False: MatchEvent.objects.create(
        match=m, event_type=et(football, code), team=team, player=player, related_player=rel,
        period=period, clock_seconds=cs, created_by=fb_reporter, is_voided=voided,
        voided_by=fb_reporter if voided else None, voided_at=timezone.now() if voided else None)
    mk("GOAL", lions, striker, winger, 1, 600)
    mk("GOAL", lions, striker, None, 2, 300)
    mk("GOAL", lions, striker, None, 2, 400, voided=True)
    mk("OWN_GOAL", eagles, eagles.roster[3], None, 1, 100)
    mk("YELLOW_CARD", lions, striker, None, 1, 900)
    mk("SUBSTITUTION", lions, striker, sub, 2, 1500)  # off at 70'

    s = api().get(f"/api/v1/players/{striker.slug}/stats/").data
    assert (s["goals"], s["assists"], s["appearances"], s["starts"]) == (2, 0, 1, 1)
    assert s["by_event_type"] == {"GOAL": 2, "YELLOW_CARD": 1}
    assert s["minutes_played"] == 70
    assert api().get(f"/api/v1/players/{winger.slug}/stats/").data["assists"] == 1
    sub_stats = api().get(f"/api/v1/players/{sub.slug}/stats/").data
    assert sub_stats["appearances"] == 1 and sub_stats["starts"] == 0
    assert sub_stats["minutes_played"] == 20
    og = api().get(f"/api/v1/players/{eagles.roster[3].slug}/stats/").data
    assert og["goals"] == 0 and og["own_goals"] == 1

    top = api().get(f"/api/v1/competitions/{league.id}/top-scorers/").data
    assert top[0]["player"]["slug"] == striker.slug and top[0]["goals"] == 2
    assert len(top) == 1
    ts = api().get(f"/api/v1/teams/{lions.slug}/stats/").data
    assert (ts["played"], ts["won"], ts["score_for"]) == (1, 1, 2)


def test_knockout_winner_advances(api, superadmin, teams, venue, football):
    from competitions.models import Competition, CompetitionTeam
    cup = Competition.objects.create(sport=football, name="KO Cup", competition_type="CUP",
                                     start_date=dt.date(2026, 1, 1), end_date=dt.date(2026, 2, 1),
                                     points_for_win=3, points_for_draw=1,
                                     **{**football.rules_dict(), "shootout_enabled": True})
    for t in teams:
        CompetitionTeam.objects.create(competition=cup, team=t)
    semis = CompetitionStage.objects.create(competition=cup, name="Semi", stage_type="KNOCKOUT",
                                            sequence=1, two_legged=True)
    final = CompetitionStage.objects.create(competition=cup, name="Final", stage_type="KNOCKOUT",
                                            sequence=2)
    final_tie = KnockoutTie.objects.create(stage=final, slot=1)
    tie = KnockoutTie.objects.create(stage=semis, slot=1, home_team=teams[0], away_team=teams[1],
                                     advances_to_tie=final_tie, advances_to_slot="HOME")
    leg1 = make_match(teams[0], teams[1], venue, superadmin, cup, stage=semis, knockout_tie=tie,
                      leg_number=1, when=when(1))
    leg2 = make_match(teams[1], teams[0], venue, superadmin, cup, stage=semis, knockout_tie=tie,
                      leg_number=2, when=when(8))
    leg1.status = "FINISHED"
    leg1.home_score, leg1.away_score = 2, 1
    leg1.finished_at = timezone.now()
    leg1.save()
    c = api(superadmin)
    c.post(f"/api/v1/matches/{leg2.id}/status/", {"status": "LIVE"})
    c.post(f"/api/v1/matches/{leg2.id}/events/", {"event_type": et(football, "GOAL").id,
                                                  "team": teams[1].id, "player": teams[1].roster[0].id,
                                                  "period": 1, "clock_seconds": 60})
    d = c.post(f"/api/v1/matches/{leg2.id}/status/", {"status": "FINISHED"}).data
    assert d["aggregate"] == {"home": 2, "away": 2}  # level on aggregate: not decided yet
    tie.refresh_from_db()
    assert tie.winner_team_id is None
    # Super Admin records the shootout after full time; the tie is then decided.
    for code in ("SHOOTOUT_SCORED", "SHOOTOUT_SCORED"):
        c.post(f"/api/v1/matches/{leg2.id}/events/", {"event_type": et(football, code).id,
                                                      "team": teams[1].id,
                                                      "player": teams[1].roster[1].id})
    from matches.services import update_knockout_tie
    leg2.refresh_from_db()
    update_knockout_tie(leg2)
    tie.refresh_from_db()
    final_tie.refresh_from_db()
    assert tie.winner_team_id == teams[1].id and final_tie.home_team_id == teams[1].id
