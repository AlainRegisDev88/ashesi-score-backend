"""Volleyball: set-based scoring, no clock, 3-2-1 table points."""

import datetime as dt

import pytest

from competitions.models import Competition, CompetitionTeam, RankingRule
from conftest import et, finished, make_match, make_team, make_user
from matches.models import MatchReporter, PeriodScore
from sports.models import Sport

pytestmark = pytest.mark.django_db


@pytest.fixture
def volleyball(db):
    return Sport.objects.get(slug="volleyball")


@pytest.fixture
def vb_admin(volleyball):
    return make_user("vbadmin@ashesi.test", "ADMIN", volleyball)


@pytest.fixture
def vb_reporter(volleyball):
    return make_user("vbrep@ashesi.test", "REPORTER", volleyball)


@pytest.fixture
def vb_teams(volleyball, superadmin):
    return [make_team(volleyball, n, superadmin, players=8)
            for n in ("Spike Force", "Net Ninjas", "Block Party", "Dig Deep")]


@pytest.fixture
def vb_league(volleyball, vb_teams):
    comp = Competition.objects.create(
        sport=volleyball, name="Volleyball League 2026", competition_type="LEAGUE",
        start_date=dt.date(2026, 1, 1), end_date=dt.date(2026, 12, 31),
        points_for_win=3, points_for_draw=None, points_for_narrow_win=2, points_for_narrow_loss=1,
        **volleyball.rules_dict())
    for t in vb_teams:
        CompetitionTeam.objects.create(competition=comp, team=t)
    for r in RankingRule.objects.filter(sport=volleyball):
        RankingRule.objects.create(competition=comp, priority=r.priority, criterion=r.criterion)
    return comp


@pytest.fixture
def live_match(api, vb_teams, venue, vb_admin, vb_reporter, vb_league):
    m = make_match(vb_teams[0], vb_teams[1], venue, vb_admin, vb_league)
    MatchReporter.objects.create(match=m, user=vb_reporter, assigned_by=vb_admin)
    r = api(vb_reporter).post(f"/api/v1/matches/{m.id}/status/", {"status": "LIVE"})
    assert r.status_code == 200, r.data
    return m


def point(api, user, match, team, code="POINT", volleyball=None, player=None, **extra):
    sport = volleyball or match.sport
    body = {"event_type": et(sport, code).id, "team": team.id, **extra}
    if player is not None:
        body["player"] = player.id
    return api(user).post(f"/api/v1/matches/{match.id}/events/", body)


def play_set(api, user, match, home_points, away_points):
    """Log a set point by point, the losing side's points first."""
    home, away = match.home_team, match.away_team
    order = ([away] * away_points + [home] * home_points if home_points > away_points
             else [home] * home_points + [away] * away_points)
    for team in order:
        r = point(api, user, match, team)
        assert r.status_code == 201, r.data


def detail(api, match):
    return api().get(f"/api/v1/matches/{match.id}/").data


# ------------------------------------------------------------------ sport setup

def test_volleyball_is_seeded(api, volleyball):
    data = api().get("/api/v1/sports/volleyball/").data
    assert data["scoring_mode"] == "SETS" and data["has_clock"] is False
    assert (data["period_count"], data["sets_to_win"]) == (5, 3)
    assert (data["set_points_target"], data["deciding_set_points_target"], data["set_win_margin"]) \
        == (25, 15, 2)
    assert data["points_for_draw"] is None
    assert (data["points_for_narrow_win"], data["points_for_narrow_loss"]) == (2, 1)
    assert data["starters_count"] == 6
    assert {p["code"] for p in data["positions"]} == {"S", "OH", "OPP", "MB", "L", "DS"}
    assert [r["criterion"] for r in data["ranking_rule_templates"]][:4] == \
        ["POINTS", "WINS", "SET_RATIO", "SET_POINTS_RATIO"]


def test_set_rules_are_checked(api, superadmin, football, volleyball):
    client = api(superadmin)
    r = client.post("/api/v1/sports/", {"name": "Beach volleyball", "slug": "beach",
                                         "scoring_mode": "SETS", "has_clock": False,
                                         "period_count": 3})
    assert r.status_code == 400 and "set_points_target" in r.data
    r = client.post("/api/v1/sports/", {"name": "Beach volleyball", "slug": "beach",
                                         "scoring_mode": "SETS", "has_clock": False,
                                         "period_count": 4, "set_points_target": 21})
    assert r.status_code == 400 and "period_count" in r.data
    r = client.post("/api/v1/sports/", {"name": "Beach volleyball", "slug": "beach",
                                         "scoring_mode": "SETS", "has_clock": False,
                                         "period_count": 3, "set_points_target": 21,
                                         "deciding_set_points_target": 15, "set_win_margin": 2,
                                         "points_for_narrow_win": 2, "points_for_narrow_loss": 1})
    assert r.status_code == 201, r.data
    assert r.data["points_for_draw"] is None and r.data["sets_to_win"] == 2
    # a points sport can't take set rules
    r = client.patch("/api/v1/sports/football/", {"set_points_target": 25})
    assert r.status_code == 400 and "set_points_target" in r.data
    # competitions copy the set rules and narrow points, and are checked too
    base = {"sport": volleyball.id, "competition_type": "LEAGUE",
            "start_date": "2026-01-01", "end_date": "2026-06-30"}
    r = client.post("/api/v1/competitions/", {**base, "name": "Cup", "points_for_draw": 1})
    assert r.status_code == 400 and "points_for_draw" in r.data
    r = client.post("/api/v1/competitions/", {**base, "name": "Best of 3", "period_count": 3})
    assert r.status_code == 201, r.data
    assert (r.data["set_points_target"], r.data["points_for_narrow_win"], r.data["period_count"]) \
        == (25, 2, 3)
    r = client.post("/api/v1/competitions/", {**base, "name": "Odd", "period_count": 4})
    assert r.status_code == 400 and "period_count" in r.data


# ------------------------------------------------------------------ live scoring

def test_live_volleyball_match(api, live_match, vb_reporter, volleyball):
    m = live_match
    home, away = m.home_team, m.away_team
    clock = api().get(f"/api/v1/matches/{m.id}/clock/").data
    assert clock == {**clock, "has_clock": False, "current_period": 1, "period_label": "Set 1"}
    r = api(vb_reporter).post(f"/api/v1/matches/{m.id}/clock/", {"action": "start"})
    assert r.status_code == 400 and "no clock" in str(r.data)
    r = point(api, vb_reporter, m, home, clock_seconds=30)
    assert r.status_code == 400 and "clock_seconds" in r.data

    # Set 1: 25-20. A kill by a player, then plain rally points.
    r = point(api, vb_reporter, m, home, "ATTACK_KILL", player=home.roster[0])
    assert r.status_code == 201 and r.data["time_label"] == "Set 1" and r.data["clock_seconds"] is None
    play_set(api, vb_reporter, m, 24, 20)
    data = detail(api, m)
    assert (data["score"]["home"], data["score"]["away"], data["score"]["unit"]) == (1, 0, "sets")
    assert data["score"]["periods"] == [
        {"period": 1, "label": "Set 1", "home": 25, "away": 20, "is_complete": True,
         "winner": "home"},
        {"period": 2, "label": "Set 2", "home": 0, "away": 0, "is_complete": False,
         "winner": None}]  # the set being played
    assert data["clock"]["period_label"] == "Set 2"
    assert data["rules"]["sets_to_win"] == 3

    # Set 2 goes to deuce: 24-24 isn't over, 24-26 is. An error credits the opponent.
    play_set(api, vb_reporter, m, 24, 24)
    r = point(api, vb_reporter, m, home, "ERROR", player=home.roster[1])  # point to away
    assert r.status_code == 201
    m.refresh_from_db()
    assert (m.home_score, m.away_score) == (1, 0)  # 24-25: not won yet
    last = point(api, vb_reporter, m, away)
    m.refresh_from_db()
    assert (m.home_score, m.away_score) == (1, 1)
    # voiding the winning point reopens set 2
    api(vb_reporter).post(f"/api/v1/matches/{m.id}/events/{last.data['id']}/void/")
    data = detail(api, m)
    assert (data["score"]["home"], data["score"]["away"]) == (1, 0)
    assert data["score"]["periods"][-1] == {"period": 2, "label": "Set 2", "home": 24, "away": 25,
                                            "is_complete": False, "winner": None}
    assert data["clock"]["current_period"] == 2
    # can't log into a later set, and can't finish early
    r = point(api, vb_reporter, m, home, period=3)
    assert r.status_code == 400 and "period" in r.data
    r = api(vb_reporter).post(f"/api/v1/matches/{m.id}/status/", {"status": "FINISHED"})
    assert r.status_code == 400 and "3 sets" in str(r.data)
    point(api, vb_reporter, m, away)

    play_set(api, vb_reporter, m, 25, 18)  # set 3: 2-1
    play_set(api, vb_reporter, m, 25, 23)  # set 4: 3-1, match decided
    r = point(api, vb_reporter, m, home)
    assert r.status_code == 400 and "decided" in str(r.data)
    # cards still go in after the last point
    assert point(api, vb_reporter, m, away, "YELLOW_CARD", player=away.roster[2]).status_code == 201
    r = api(vb_reporter).post(f"/api/v1/matches/{m.id}/status/", {"status": "FINISHED"})
    assert r.status_code == 200, r.data
    assert (r.data["score"]["home"], r.data["score"]["away"]) == (3, 1)
    assert r.data["winner_team_id"] == home.id
    assert [(p["home"], p["away"]) for p in r.data["score"]["periods"]] == \
        [(25, 20), (24, 26), (25, 18), (25, 23)]


def test_deciding_set_is_played_to_15(api, live_match, vb_reporter):
    m = live_match
    for h, a in ((25, 20), (20, 25), (25, 22), (22, 25)):
        play_set(api, vb_reporter, m, h, a)
    m.refresh_from_db()
    assert (m.home_score, m.away_score) == (2, 2)
    play_set(api, vb_reporter, m, 15, 13)
    m.refresh_from_db()
    assert (m.home_score, m.away_score) == (3, 2)
    assert PeriodScore.objects.get(match=m, period=5).home_points == 15


def test_lineup_needs_six_starters(api, live_match, vb_reporter):
    m = live_match
    entries = [{"player": p.id, "is_starter": i < 6} for i, p in enumerate(m.home_team.roster)]
    r = api(vb_reporter).put(f"/api/v1/matches/{m.id}/lineups/",
                             {"team": m.home_team.id, "entries": entries}, format="json")
    assert r.status_code == 200, r.data
    entries[6]["is_starter"] = True
    r = api(vb_reporter).put(f"/api/v1/matches/{m.id}/lineups/",
                             {"team": m.home_team.id, "entries": entries}, format="json")
    assert r.status_code == 400 and "6 starters" in str(r.data)


# ------------------------------------------------------------------ typed-in scores

def test_score_only_sets_from_period_scores(api, vb_teams, venue, vb_admin, vb_reporter, vb_league):
    m = make_match(vb_teams[0], vb_teams[1], venue, vb_admin, vb_league, coverage_tier="SCORE_ONLY")
    MatchReporter.objects.create(match=m, user=vb_reporter, assigned_by=vb_admin)
    api(vb_reporter).post(f"/api/v1/matches/{m.id}/status/", {"status": "LIVE"})
    url = f"/api/v1/matches/{m.id}/score/"
    client = api(vb_reporter)
    # in progress: set 3 is being played
    r = client.put(url, {"period_scores": [{"home": 25, "away": 21}, {"home": 22, "away": 25},
                                           {"home": 14, "away": 10}]}, format="json")
    assert r.status_code == 200, r.data
    assert (r.data["score"]["home"], r.data["score"]["away"]) == (1, 1)
    assert r.data["score"]["periods"][-1]["is_complete"] is False
    # a set after an unfinished one is refused
    r = client.put(url, {"period_scores": [{"home": 25, "away": 21}, {"home": 22, "away": 20},
                                           {"home": 25, "away": 10}]}, format="json")
    assert r.status_code == 400 and "Set 3" in str(r.data)
    # finishing with an unfinished set is refused
    r = client.put(url, {"finish": True, "period_scores": [
        {"home": 25, "away": 21}, {"home": 25, "away": 20}, {"home": 20, "away": 18}]}, format="json")
    assert r.status_code == 400
    # sets won must agree with the set scores
    r = client.put(url, {"home_score": 3, "away_score": 0, "period_scores": [
        {"home": 25, "away": 21}, {"home": 23, "away": 25}]}, format="json")
    assert r.status_code == 400 and "home_score" in r.data
    r = client.put(url, {"finish": True, "period_scores": [
        {"home": 25, "away": 21}, {"home": 22, "away": 25}, {"home": 25, "away": 19},
        {"home": 21, "away": 25}, {"home": 16, "away": 14}]}, format="json")
    assert r.status_code == 200, r.data
    assert (r.data["status"], r.data["score"]["home"], r.data["score"]["away"]) == ("FINISHED", 3, 2)
    assert len(r.data["score"]["periods"]) == 5


def test_results_only_takes_sets_won(api, vb_teams, venue, vb_admin, vb_league):
    m = make_match(vb_teams[2], vb_teams[3], venue, vb_admin, vb_league, coverage_tier="RESULTS_ONLY")
    url = f"/api/v1/matches/{m.id}/score/"
    r = api(vb_admin).put(url, {"home_score": 2, "away_score": 1, "finish": True}, format="json")
    assert r.status_code == 400 and "3 sets" in str(r.data)
    r = api(vb_admin).put(url, {"home_score": 4, "away_score": 1, "finish": True}, format="json")
    assert r.status_code == 400
    r = api(vb_admin).put(url, {"home_score": 0, "away_score": 3, "finish": True}, format="json")
    assert r.status_code == 200, r.data
    assert r.data["winner_team_id"] == vb_teams[3].id and r.data["score"]["periods"] == []


def test_match_form_checks_set_rules(api, vb_admin, vb_teams, venue, vb_league):
    base = {"sport": vb_league.sport_id, "competition": vb_league.id, "home_team": vb_teams[0].id,
            "away_team": vb_teams[1].id, "venue": venue.id, "scheduled_at": "2026-06-01T10:00:00Z"}
    r = api(vb_admin).post("/api/v1/matches/", {**base, "period_count": 2}, format="json")
    assert r.status_code == 400 and "period_count" in r.data
    r = api(vb_admin).post("/api/v1/matches/", {**base, "extra_time_enabled": True,
                                                "extra_time_period_length_seconds": 300},
                           format="json")
    assert r.status_code == 400 and "extra_time_enabled" in r.data
    r = api(vb_admin).post("/api/v1/matches/", {**base, "period_count": 3}, format="json")
    assert r.status_code == 201, r.data
    assert r.data["rules"]["sets_to_win"] == 2 and r.data["sport"]["scoring_mode"] == "SETS"


# ------------------------------------------------------------------ tables and stats

def sets_match(teams, venue, user, comp, home, away, set_scores, day):
    """A finished match with its set points, as the score form would store them."""
    hs = sum(1 for h, a in set_scores if h > a)
    m = finished(teams[home], teams[away], venue, user, comp, hs, len(set_scores) - hs,
                 when=dt.datetime(2026, 3, day, 10, 0, tzinfo=dt.UTC))
    for i, (h, a) in enumerate(set_scores, 1):
        PeriodScore.objects.create(match=m, period=i, home_points=h, away_points=a, is_complete=True)
    return m


def test_standings_use_3_2_1_points_and_ratios(api, vb_teams, venue, vb_admin, vb_league):
    t = vb_teams
    s3_0 = [(25, 20)] * 3
    s3_2 = [(25, 20), (20, 25), (25, 20), (20, 25), (15, 13)]
    sets_match(t, venue, vb_admin, vb_league, 0, 1, s3_0, 1)  # A beats B 3-0: A 3
    sets_match(t, venue, vb_admin, vb_league, 2, 3, s3_2, 2)  # C beats D 3-2: C 2, D 1
    sets_match(t, venue, vb_admin, vb_league, 1, 3, s3_2, 3)  # B beats D 3-2: B 2, D 1
    rows = api().get(f"/api/v1/competitions/{vb_league.id}/standings/").data["tables"][0]
    assert rows["unit"] == "sets"
    by_name = {r["team"]["name"]: r for r in rows["rows"]}
    assert {n: r["points"] for n, r in by_name.items()} == \
        {"Spike Force": 3, "Net Ninjas": 2, "Block Party": 2, "Dig Deep": 2}
    a = by_name["Spike Force"]
    assert (a["won"], a["lost"], a["drawn"], a["score_for"], a["score_against"]) == (1, 0, 0, 3, 0)
    assert a["set_ratio"] is None  # nothing lost: shown as "max"
    assert (a["set_points_for"], a["set_points_against"]) == (75, 60)
    # Net Ninjas and Block Party are level on points and wins: set ratio (3/5 vs 3/2) decides.
    # Dig Deep has the same points but no wins.
    order = [r["team"]["name"] for r in rows["rows"]]
    assert order == ["Spike Force", "Block Party", "Net Ninjas", "Dig Deep"]
    assert by_name["Block Party"]["set_ratio"] == 1.5
    assert by_name["Net Ninjas"]["set_ratio"] == 0.6
    assert by_name["Dig Deep"]["form"] == ["L", "L"]


def test_player_stats_count_sets_not_minutes(api, live_match, vb_reporter, volleyball):
    m = live_match
    home = m.home_team
    entries = [{"player": p.id, "is_starter": i < 6} for i, p in enumerate(home.roster)]
    api(vb_reporter).put(f"/api/v1/matches/{m.id}/lineups/",
                         {"team": home.id, "entries": entries}, format="json")
    point(api, vb_reporter, m, home, "ACE", player=home.roster[0])
    for _ in range(3):
        play_set(api, vb_reporter, m, 25 if _ else 24, 15)
    api(vb_reporter).post(f"/api/v1/matches/{m.id}/status/", {"status": "FINISHED"})
    data = api().get(f"/api/v1/players/{home.roster[0].slug}/stats/").data
    assert data["appearances"] == 1 and data["sets_played"] == 3 and data["minutes_played"] == 0
    assert data["points"] == 1 and data["by_event_type"] == {"ACE": 1}


# ------------------------------------------------------------------ match format and leaders

def test_reporter_sets_best_of_3_before_the_start(api, vb_teams, venue, vb_admin, vb_reporter,
                                                  vb_league, volleyball):
    m = make_match(vb_teams[0], vb_teams[1], venue, vb_admin, vb_league)
    url = f"/api/v1/matches/{m.id}/format/"
    other = make_user("other.rep@ashesi.test", "REPORTER", volleyball)
    assert api(other).patch(url, {"period_count": 3}).status_code == 403
    MatchReporter.objects.create(match=m, user=vb_reporter, assigned_by=vb_admin)
    r = api(vb_reporter).patch(url, {"period_count": 4})
    assert r.status_code == 400 and "period_count" in r.data
    r = api(vb_reporter).patch(url, {"period_count": 3, "set_points_target": 21})
    assert r.status_code == 200, r.data
    assert (r.data["rules"]["period_count"], r.data["rules"]["sets_to_win"],
            r.data["rules"]["set_points_target"]) == (3, 2, 21)
    assert vb_league.period_count == 5  # the competition keeps its own default
    api(vb_reporter).post(f"/api/v1/matches/{m.id}/status/", {"status": "LIVE"})
    play_set(api, vb_reporter, m, 21, 15)
    play_set(api, vb_reporter, m, 21, 19)
    m.refresh_from_db()
    assert (m.home_score, m.away_score) == (2, 0)
    assert api(vb_reporter).post(f"/api/v1/matches/{m.id}/status/",
                                 {"status": "FINISHED"}).status_code == 200
    r = api(vb_admin).patch(url, {"period_count": 5})
    assert r.status_code == 400 and "before the match starts" in str(r.data)


def test_volleyball_leaders(api, live_match, vb_reporter, vb_league):
    m = live_match
    home = m.home_team
    setter, hitter, blocker, libero = home.roster[0], home.roster[1], home.roster[2], home.roster[5]
    for body in ({"code": "ATTACK_KILL", "player": hitter, "related_player": setter},
                 {"code": "ATTACK_KILL", "player": hitter, "related_player": setter},
                 {"code": "ATTACK_ERROR", "player": hitter},  # point to away
                 {"code": "BLOCK", "player": blocker},
                 {"code": "ACE", "player": blocker},
                 {"code": "DIG", "player": libero},
                 {"code": "RECEPTION", "player": libero}):
        code = body.pop("code")
        extra = {k: v.id for k, v in body.items() if k != "player"}
        r = point(api, vb_reporter, m, home, code, player=body["player"], **extra)
        assert r.status_code == 201, r.data
    play_set(api, vb_reporter, m, 21, 0)  # set 1: 4 + 21 = 25 vs 1
    play_set(api, vb_reporter, m, 25, 10)
    play_set(api, vb_reporter, m, 25, 10)
    api(vb_reporter).post(f"/api/v1/matches/{m.id}/status/", {"status": "FINISHED"})

    data = api().get("/api/v1/leaders/", {"sport": "volleyball"}).data
    cats = {c["key"]: c for c in data["categories"]}
    assert list(cats) == ["scorers", "attackers", "blockers", "servers", "setters", "diggers",
                          "receivers"]
    top = cats["scorers"]["rows"][0]
    assert top["player"]["id"] == blocker.id or top["player"]["id"] == hitter.id
    attackers = {r["player"]["id"]: r for r in cats["attackers"]["rows"]}
    assert (attackers[hitter.id]["total"], attackers[hitter.id]["errors"],
            attackers[hitter.id]["success_pct"]) == (2, 1, 66.7)
    assert cats["setters"]["rows"][0]["player"]["id"] == setter.id
    assert cats["setters"]["rows"][0]["value"] == round(2 / 3, 2)  # 2 assists in a 3-set match
    assert cats["blockers"]["rows"][0]["sets_played"] == 3
    assert cats["diggers"]["rows"][0]["player"]["id"] == libero.id
    assert cats["receivers"]["unit"] == "excellent receptions per set"
    # the same through the competition, and one category at a time
    r = api().get(f"/api/v1/competitions/{vb_league.id}/leaders/", {"category": "servers"})
    assert [c["key"] for c in r.data["categories"]] == ["servers"]
    assert api().get("/api/v1/leaders/").status_code == 400


def test_reporter_control_panel(api, live_match, vb_reporter, volleyball):
    m = live_match
    home = m.home_team
    entries = [{"player": p.id, "is_starter": i < 6} for i, p in enumerate(home.roster)]
    api(vb_reporter).put(f"/api/v1/matches/{m.id}/lineups/",
                         {"team": home.id, "entries": entries}, format="json")
    url = f"/api/v1/matches/{m.id}/control-panel/"
    assert api().get(url).status_code in (401, 403)
    data = api(vb_reporter).get(url).data
    groups = {a["code"]: a["group"] for a in data["actions"]}
    assert groups["ATTACK_KILL"] == "scoring" and groups["SERVICE_ERROR"] == "errors"
    assert groups["DIG"] == "other" and groups["SUBSTITUTION"] == "substitutions"
    kill = next(a for a in data["actions"] if a["code"] == "ATTACK_KILL")
    assert kill["player_required"] and kill["related_player_role"] == "ASSIST"
    assert not next(a for a in data["actions"] if a["code"] == "POINT")["player_required"]
    assert len(data["teams"]["home"]["on_court"]) == 6 and len(data["teams"]["home"]["bench"]) == 2
    assert data["teams"]["away"]["has_lineup"] is False
    # a kill needs the player picked from the grid
    r = point(api, vb_reporter, m, home, "ATTACK_KILL")
    assert r.status_code == 400 and "player" in r.data
    # a substitution moves players between court and bench
    off, on = home.roster[2], home.roster[7]
    r = point(api, vb_reporter, m, home, "SUBSTITUTION", player=off, related_player=on.id)
    assert r.status_code == 201, r.data
    data = api(vb_reporter).get(url).data["teams"]["home"]
    court = {p["id"] for p in data["on_court"]}
    assert on.id in court and off.id not in court
    assert off.id in {p["id"] for p in data["bench"]}
