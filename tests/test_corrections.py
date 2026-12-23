"""Corrections, abandoned matches and edits that arrive while a match is being reported."""

import datetime as dt
import threading

import pytest
from django.db import connection

from competitions.models import Competition, CompetitionStage, CompetitionTeam, KnockoutTie
from conftest import et, make_match
from matches import services
from matches.models import LineupEntry, Match

pytestmark = pytest.mark.django_db


def post_event(client, match, code, team, clock=60):
    return client.post(f"/api/v1/matches/{match.id}/events/", {
        "event_type": et(match.sport, code).id, "team": team.id, "player": team.roster[0].id,
        **({} if code.startswith("SHOOTOUT") else {"period": 1, "clock_seconds": clock})})


def set_status(client, match, status, **extra):
    return client.post(f"/api/v1/matches/{match.id}/status/", {"status": status, **extra})


# ---------------------------------------------------------------- knockout corrections

@pytest.fixture
def semi(football, teams, venue, superadmin):
    """A one-leg semi-final (Lions v Eagles) feeding the final's home side; Sharks wait there."""
    cup = Competition.objects.create(
        sport=football, name="Cup", competition_type="CUP", start_date=dt.date(2026, 1, 1),
        end_date=dt.date(2026, 12, 31), points_for_win=3, points_for_draw=1,
        **{**football.rules_dict(), "shootout_enabled": True})
    for t in teams:
        CompetitionTeam.objects.create(competition=cup, team=t)
    semis = CompetitionStage.objects.create(competition=cup, name="Semi", stage_type="KNOCKOUT", sequence=1)
    final = CompetitionStage.objects.create(competition=cup, name="Final", stage_type="KNOCKOUT", sequence=2)
    final_tie = KnockoutTie.objects.create(stage=final, slot=1, away_team=teams[2])
    tie = KnockoutTie.objects.create(stage=semis, slot=1, home_team=teams[0], away_team=teams[1],
                                     advances_to_tie=final_tie, advances_to_slot="HOME")
    match = make_match(teams[0], teams[1], venue, superadmin, cup, stage=semis, knockout_tie=tie)
    match.tie, match.final_tie, match.final_stage = tie, final_tie, final
    return match


def bracket(semi):
    semi.tie.refresh_from_db()
    semi.final_tie.refresh_from_db()
    return semi.tie.winner_team_id, semi.final_tie.home_team_id


def test_correcting_a_finished_tie_moves_the_right_team_on(api, superadmin, semi, teams, venue):
    c = api(superadmin)
    lions, eagles, sharks, _ = teams
    set_status(c, semi, "LIVE")
    goal = post_event(c, semi, "GOAL", lions)
    set_status(c, semi, "FINISHED")
    assert bracket(semi) == (lions.id, lions.id)
    fixture = make_match(lions, sharks, venue, superadmin, semi.competition,
                         stage=semi.final_stage, knockout_tie=semi.final_tie)
    LineupEntry.objects.create(match=fixture, team=lions, player=lions.roster[0], is_starter=True)

    # The goal is struck off: level, so nobody has won the tie.
    c.post(f"/api/v1/matches/{semi.id}/events/{goal.data['id']}/void/")
    assert bracket(semi) == (None, None)
    # It was the Eagles' goal. They go through, and take over the fixture already scheduled.
    post_event(c, semi, "GOAL", eagles)
    assert bracket(semi) == (eagles.id, eagles.id)
    fixture.refresh_from_db()
    assert (fixture.home_team_id, fixture.away_team_id) == (eagles.id, sharks.id)
    assert not fixture.lineup_entries.exists()


def test_correction_leaves_a_next_round_that_has_started(api, superadmin, semi, teams, venue):
    c = api(superadmin)
    lions, eagles, sharks, _ = teams
    set_status(c, semi, "LIVE")
    goal = post_event(c, semi, "GOAL", lions)
    set_status(c, semi, "FINISHED")
    fixture = make_match(lions, sharks, venue, superadmin, semi.competition,
                         stage=semi.final_stage, knockout_tie=semi.final_tie)
    set_status(c, fixture, "LIVE")
    c.post(f"/api/v1/matches/{semi.id}/events/{goal.data['id']}/void/")
    post_event(c, semi, "GOAL", eagles)
    assert bracket(semi) == (eagles.id, lions.id)
    fixture.refresh_from_db()
    assert fixture.home_team_id == lions.id


def test_a_correction_that_changes_nothing_keeps_a_winner_set_by_hand(api, superadmin, semi, teams):
    c = api(superadmin)
    set_status(c, semi, "LIVE")
    set_status(c, semi, "FINISHED")  # 0-0
    KnockoutTie.objects.filter(pk=semi.tie.pk).update(winner_team=teams[1])
    assert post_event(c, semi, "YELLOW_CARD", teams[0]).status_code == 201
    assert bracket(semi)[0] == teams[1].id


def test_typed_score_correction_moves_the_right_team_on(api, superadmin, semi, teams):
    Match.objects.filter(pk=semi.pk).update(coverage_tier="RESULTS_ONLY")
    c = api(superadmin)
    url = f"/api/v1/matches/{semi.id}/score/"
    assert c.put(url, {"home_score": 1, "away_score": 0, "finish": True}).status_code == 200
    assert bracket(semi) == (teams[0].id, teams[0].id)
    assert c.put(url, {"home_score": 1, "away_score": 2}).status_code == 200
    assert bracket(semi) == (teams[1].id, teams[1].id)


# ---------------------------------------------------------------- edits during a live match

@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_edit_waits_for_a_goal_being_logged(api, fb_admin, superadmin, league, teams, venue):
    """An Admin's edit sent while a goal is being saved must not write the old score back."""
    from django.db import transaction

    match = make_match(teams[0], teams[1], venue, superadmin, league)
    set_status(api(superadmin), match, "LIVE")
    result = {}

    def edit():
        try:
            result["status"] = api(fb_admin).patch(
                f"/api/v1/matches/{match.id}/", {"scheduled_at": "2026-06-01T16:00:00Z"}).status_code
        finally:
            connection.close()

    thread = threading.Thread(target=edit)
    with transaction.atomic():
        services.create_event(superadmin, match.id, {
            "event_type": et(match.sport, "GOAL"), "team": teams[0], "player": teams[0].roster[0],
            "period": 1, "clock_seconds": 60})
        thread.start()
        thread.join(timeout=1.5)
        assert thread.is_alive(), "the edit should wait for the match lock"
    thread.join(timeout=10)
    match.refresh_from_db()
    assert result["status"] == 200
    assert (match.home_score, match.away_score, match.status) == (1, 0, "LIVE")
    assert match.scheduled_at.hour == 16


def test_teams_are_fixed_once_the_match_starts(api, fb_admin, superadmin, league, teams, venue):
    match = make_match(teams[0], teams[1], venue, superadmin, league)
    url = f"/api/v1/matches/{match.id}/"
    LineupEntry.objects.create(match=match, team=teams[0], player=teams[0].roster[0], is_starter=True)
    assert api(fb_admin).patch(url, {"home_team": teams[2].id}).status_code == 200
    assert not match.lineup_entries.exists()  # the swapped-out team's lineup goes with it
    set_status(api(superadmin), match, "LIVE")
    r = api(fb_admin).patch(url, {"home_team": teams[3].id})
    assert r.status_code == 400 and "home_team" in r.data
    # Sending the same teams back, as the edit form does, is fine.
    assert api(fb_admin).patch(url, {"home_team": teams[2].id, "away_team": teams[1].id}).status_code == 200
    post_event(api(superadmin), match, "GOAL", teams[1])
    assert api(superadmin).patch(url, {"home_team": teams[3].id}).status_code == 400


# ---------------------------------------------------------------- abandoned matches

def test_abandoned_match_resumes_where_it_stopped(api, fb_admin, league, teams, venue, superadmin):
    c = api(fb_admin)
    match = make_match(teams[0], teams[1], venue, superadmin, league)
    set_status(c, match, "LIVE")
    c.post(f"/api/v1/matches/{match.id}/clock/", {"action": "start"})
    c.post(f"/api/v1/matches/{match.id}/clock/", {"action": "set", "seconds": 1200})
    post_event(c, match, "GOAL", teams[0])
    match.refresh_from_db()
    kick_off = match.started_at

    r = set_status(c, match, "POSTPONED")
    assert r.status_code == 200 and r.data["score"] is None
    match.refresh_from_db()
    assert not match.clock.is_running and match.clock.accumulated_seconds >= 1200
    assert set_status(c, match, "SCHEDULED", scheduled_at="2026-06-08T15:00:00Z").status_code == 200
    # Play has begun, so an Admin can't delete it, change the format or swap teams.
    url = f"/api/v1/matches/{match.id}/"
    assert c.delete(url).status_code == 400
    assert c.patch(f"{url}format/", {"period_length_seconds": 1800}).status_code == 400
    assert c.patch(url, {"home_team": teams[2].id}).status_code == 400

    r = set_status(c, match, "LIVE")
    assert r.data["score"]["home"] == 1 and r.data["clock"]["elapsed_seconds"] >= 1200
    match.refresh_from_db()
    assert match.started_at == kick_off


def test_live_match_can_be_cancelled_by_an_admin_only(api, fb_admin, fb_reporter, league, teams, venue, superadmin):
    match = make_match(teams[0], teams[1], venue, superadmin, league)
    match.reporters.create(user=fb_reporter, assigned_by=superadmin)
    set_status(api(fb_reporter), match, "LIVE")
    assert set_status(api(fb_reporter), match, "CANCELLED").status_code == 403
    assert set_status(api(fb_admin), match, "CANCELLED").status_code == 200
    rows = api().get(f"/api/v1/competitions/{league.id}/standings/").data["tables"][0]["rows"]
    assert all(row["played"] == 0 for row in rows)


# ---------------------------------------------------------------- bad input

@pytest.mark.parametrize("path", [
    "matches/?competition=abc", "matches/?stage=x", "matches/?group=x", "matches/?knockout_tie=-1",
    "matches/?date=2026-02-31", "matches/?date_from=soon",
    "top-scorers/?competition=abc", "top-scorers/?sport=football", "top-scorers/?limit=ten",
    "leaders/?sport=football&competition=abc", "leaders/?sport=football&limit=x",
    "teams/lions/stats/?competition=abc", "players/lions-p0/stats/?competition=abc",
    "competitions/{league}/top-scorers/?limit=x", "competitions/{league}/leaders/?limit=-5",
])
def test_bad_query_values_are_a_400(api, league, path):
    assert api().get(f"/api/v1/{path.format(league=league.id)}").status_code == 400


def test_voiding_an_unknown_event_is_a_404(api, superadmin, league, teams, venue):
    match = make_match(teams[0], teams[1], venue, superadmin, league)
    assert api(superadmin).post(f"/api/v1/matches/{match.id}/events/99999/void/").status_code == 404
