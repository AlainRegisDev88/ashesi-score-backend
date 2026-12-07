import datetime as dt

import pytest
from django.utils import timezone

from conftest import et, make_match, make_team
from core.models import AuditLog
from matches.models import MatchClock, MatchReporter

pytestmark = pytest.mark.django_db


@pytest.fixture
def match(teams, venue, fb_admin, fb_reporter, league):
    m = make_match(teams[0], teams[1], venue, fb_admin, league)
    MatchReporter.objects.create(match=m, user=fb_reporter, assigned_by=fb_admin)
    return m


def lineup_payload(team, starters=11, bench=3):
    return {"team": team.id, "entries": (
        [{"player": p.id, "is_starter": True} for p in team.roster[:starters]]
        + [{"player": p.id, "is_starter": False} for p in team.roster[starters:starters + bench]])}


def go_live(api, user, match):
    r = api(user).post(f"/api/v1/matches/{match.id}/status/", {"status": "LIVE"})
    assert r.status_code == 200, r.data
    return r


def test_admin_schedules_match_and_rules_are_copied(api, fb_admin, teams, venue, league, fb_reporter):
    r = api(fb_admin).post("/api/v1/matches/", {
        "sport": league.sport_id, "competition": league.id, "home_team": teams[0].id,
        "away_team": teams[1].id, "venue": venue.id, "scheduled_at": "2026-06-01T15:00:00Z",
        "reporters": [fb_reporter.id], "period_length_seconds": 1800})
    assert r.status_code == 201, r.data
    assert r.data["rules"]["period_length_seconds"] == 1800       # overridden
    assert r.data["rules"]["has_stoppage_time"] is True           # copied from the league
    assert r.data["reporters"][0]["email"] == fb_reporter.email
    assert r.data["score"] is None


def test_scheduling_rules(api, fb_admin, fb_reporter, bb_admin, teams, venue, league, football):
    base = {"sport": football.id, "competition": league.id, "home_team": teams[0].id,
            "away_team": teams[1].id, "venue": venue.id, "scheduled_at": "2026-06-01T15:00:00Z"}
    assert api(fb_reporter).post("/api/v1/matches/", base).status_code == 403
    assert api(bb_admin).post("/api/v1/matches/", base).status_code == 403
    same = api(fb_admin).post("/api/v1/matches/", {**base, "away_team": teams[0].id})
    assert same.status_code == 400
    outsider = make_team(football, "Outsiders", fb_admin, players=1)
    r = api(fb_admin).post("/api/v1/matches/", {**base, "away_team": outsider.id})
    assert r.status_code == 400 and "away_team" in r.data
    friendly = api(fb_admin).post("/api/v1/matches/", {**base, "competition": None,
                                                       "away_team": outsider.id})
    assert friendly.status_code == 201 and friendly.data["is_friendly"]


def test_unassigned_reporter_is_blocked(api, match, football):
    from conftest import make_user
    other = make_user("other@ashesi.test", "REPORTER", football)
    r = api(other).post(f"/api/v1/matches/{match.id}/status/", {"status": "LIVE"})
    assert r.status_code == 403


def test_full_live_match_flow(api, match, fb_reporter, football, teams):
    lions, eagles = teams[0], teams[1]
    rep = api(fb_reporter)

    assert rep.put(f"/api/v1/matches/{match.id}/lineups/", lineup_payload(lions)).status_code == 200
    r = rep.put(f"/api/v1/matches/{match.id}/lineups/", lineup_payload(eagles))
    assert r.status_code == 200 and len(r.data["away"]["starters"]) == 11

    go_live(api, fb_reporter, match)
    assert MatchClock.objects.filter(match=match).exists()
    assert rep.post(f"/api/v1/matches/{match.id}/clock/", {"action": "start"}).status_code == 200
    assert rep.post(f"/api/v1/matches/{match.id}/clock/", {"action": "start"}).status_code == 400

    goal = rep.post(f"/api/v1/matches/{match.id}/events/", {
        "event_type": et(football, "GOAL").id, "team": lions.id, "player": lions.roster[9].id,
        "related_player": lions.roster[8].id, "period": 1, "clock_seconds": 600})
    assert goal.status_code == 201, goal.data
    assert goal.data["time_label"] == "11'"
    own_goal = rep.post(f"/api/v1/matches/{match.id}/events/", {
        "event_type": et(football, "OWN_GOAL").id, "team": lions.id, "player": lions.roster[2].id,
        "period": 1, "clock_seconds": 2760})
    assert own_goal.status_code == 201
    assert own_goal.data["time_label"] == "45+2'"

    detail = api().get(f"/api/v1/matches/{match.id}/").data
    assert detail["score"]["home"] == 1 and detail["score"]["away"] == 1
    assert len(detail["events"]) == 2 and detail["clock"]["is_running"]
    assert detail["reporters"] is None  # hidden from the public

    void = rep.post(f"/api/v1/matches/{match.id}/events/{own_goal.data['id']}/void/")
    assert void.status_code == 200 and void.data["is_voided"]
    detail = api().get(f"/api/v1/matches/{match.id}/").data
    assert (detail["score"]["home"], detail["score"]["away"]) == (1, 0)
    assert AuditLog.objects.filter(action="VOID", entity_type="MatchEvent").count() == 1

    assert rep.post(f"/api/v1/matches/{match.id}/clock/", {"action": "next_period"}).status_code == 200
    r = rep.post(f"/api/v1/matches/{match.id}/clock/", {"action": "next_period"})
    assert r.status_code == 400  # no extra time in this league

    sub = rep.post(f"/api/v1/matches/{match.id}/events/", {
        "event_type": et(football, "SUBSTITUTION").id, "team": eagles.id,
        "player": eagles.roster[10].id, "related_player": eagles.roster[11].id,
        "period": 2, "clock_seconds": 1200})
    assert sub.status_code == 201
    assert sub.data["time_label"] == "66'"

    r = rep.post(f"/api/v1/matches/{match.id}/status/", {"status": "FINISHED"})
    assert r.status_code == 200 and r.data["status"] == "FINISHED"
    assert r.data["winner_team_id"] == lions.id
    clock = MatchClock.objects.get(match=match)
    assert not clock.is_running

    # After full time only a Super Admin may change anything.
    r = rep.post(f"/api/v1/matches/{match.id}/events/{goal.data['id']}/void/")
    assert r.status_code == 403


def test_super_admin_can_correct_finished_match(api, match, fb_reporter, superadmin, football, teams):
    go_live(api, fb_reporter, match)
    api(fb_reporter).post(f"/api/v1/matches/{match.id}/status/", {"status": "FINISHED"})
    r = api(superadmin).post(f"/api/v1/matches/{match.id}/events/", {
        "event_type": et(football, "GOAL").id, "team": teams[1].id, "player": teams[1].roster[0].id,
        "period": 2, "clock_seconds": 100})
    assert r.status_code == 201
    match.refresh_from_db()
    assert match.away_score == 1


def test_event_validation(api, match, fb_reporter, football, basketball, teams):
    go_live(api, fb_reporter, match)
    rep = api(fb_reporter)
    url = f"/api/v1/matches/{match.id}/events/"
    stranger = teams[2].roster[0]
    r = rep.post(url, {"event_type": et(football, "GOAL").id, "team": teams[0].id,
                       "player": stranger.id, "period": 1, "clock_seconds": 5})
    assert r.status_code == 400 and "player" in r.data
    r = rep.post(url, {"event_type": et(basketball, "POINTS_3").id, "team": teams[0].id,
                       "period": 1, "clock_seconds": 5})
    assert r.status_code == 400 and "event_type" in r.data
    r = rep.post(url, {"event_type": et(football, "SUBSTITUTION").id, "team": teams[0].id,
                       "player": teams[0].roster[1].id, "period": 1, "clock_seconds": 5})
    assert r.status_code == 400
    r = rep.post(url, {"event_type": et(football, "SHOOTOUT_SCORED").id, "team": teams[0].id,
                       "player": teams[0].roster[1].id})
    assert r.status_code == 400  # shootouts not enabled in a league


def test_event_uses_live_clock_when_time_not_given(api, match, fb_reporter, football, teams):
    go_live(api, fb_reporter, match)
    clock = MatchClock.objects.get(match=match)
    clock.accumulated_seconds = 300
    clock.save()
    r = api(fb_reporter).post(f"/api/v1/matches/{match.id}/events/", {
        "event_type": et(football, "YELLOW_CARD").id, "team": teams[0].id,
        "player": teams[0].roster[3].id})
    assert r.status_code == 201
    assert r.data["period"] == 1 and r.data["clock_seconds"] == 300


def test_clock_maths_and_manual_correction(api, match, fb_reporter):
    go_live(api, fb_reporter, match)
    clock = MatchClock.objects.get(match=match)
    clock.is_running = True
    clock.last_started_at = timezone.now() - dt.timedelta(seconds=90)
    clock.accumulated_seconds = 30
    clock.save()
    state = api().get(f"/api/v1/matches/{match.id}/clock/").data
    assert 119 <= state["elapsed_seconds"] <= 121
    assert state["period_label"] == "1st Half"

    r = api(fb_reporter).post(f"/api/v1/matches/{match.id}/clock/", {"action": "pause"})
    assert not r.data["is_running"] and 119 <= r.data["accumulated_seconds"] <= 121
    r = api(fb_reporter).post(f"/api/v1/matches/{match.id}/clock/", {"action": "set", "seconds": 1500})
    assert r.data["elapsed_seconds"] == 1500
    r = api(fb_reporter).post(f"/api/v1/matches/{match.id}/clock/",
                              {"action": "added_time", "seconds": 180})
    assert r.data["added_time_seconds"] == 180
    assert AuditLog.objects.filter(entity_type="MatchClock").count() == 3


def test_basketball_clock_counts_down(api, basketball, superadmin, venue):
    from conftest import make_team
    home = make_team(basketball, "Hoops", superadmin, players=8)
    away = make_team(basketball, "Dunkers", superadmin, players=8)
    m = make_match(home, away, venue, superadmin)
    api(superadmin).post(f"/api/v1/matches/{m.id}/status/", {"status": "LIVE"})
    r = api(superadmin).post(f"/api/v1/matches/{m.id}/clock/", {"action": "set", "seconds": 130})
    assert r.data["display_seconds"] == 600 - 130
    assert r.data["period_label"] == "Q1"
    ev = api(superadmin).post(f"/api/v1/matches/{m.id}/events/", {
        "event_type": et(basketball, "POINTS_3").id, "team": home.id, "player": home.roster[0].id,
        "period": 1, "clock_seconds": 130})
    assert ev.data["time_label"] == "Q1 07:50"
    m.refresh_from_db()
    assert m.home_score == 3
    # basketball has unlimited overtime
    for _ in range(6):
        assert api(superadmin).post(f"/api/v1/matches/{m.id}/clock/",
                                    {"action": "next_period"}).status_code == 200
    assert api().get(f"/api/v1/matches/{m.id}/clock/").data["period_label"] == "Extra time 3"


def test_lineup_validation(api, match, fb_reporter, teams):
    rep = api(fb_reporter)
    r = rep.put(f"/api/v1/matches/{match.id}/lineups/", lineup_payload(teams[0], starters=10))
    assert r.status_code == 400  # football needs 11 starters
    bad = lineup_payload(teams[0])
    bad["entries"][0]["player"] = teams[2].roster[0].id
    assert rep.put(f"/api/v1/matches/{match.id}/lineups/", bad).status_code == 400


def test_shootout_in_cup_match(api, superadmin, teams, venue, football):
    m = make_match(teams[0], teams[1], venue, superadmin, shootout_enabled=True)
    api(superadmin).post(f"/api/v1/matches/{m.id}/status/", {"status": "LIVE"})
    url = f"/api/v1/matches/{m.id}/events/"
    for team, code in ((teams[0], "SHOOTOUT_SCORED"), (teams[1], "SHOOTOUT_MISSED"),
                       (teams[0], "SHOOTOUT_SCORED")):
        r = api(superadmin).post(url, {"event_type": et(football, code).id, "team": team.id,
                                       "player": team.roster[5].id})
        assert r.status_code == 201, r.data
        assert r.data["period"] is None and r.data["time_label"] == "Shootout"
    r = api(superadmin).post(f"/api/v1/matches/{m.id}/status/", {"status": "FINISHED"})
    score = r.data["score"]
    assert (score["home"], score["away"], score["home_shootout"], score["away_shootout"]) == (0, 0, 2, 0)
    assert score["unit"] == "points"
    assert r.data["winner_team_id"] == teams[0].id


def test_response_shape_depends_on_coverage_tier(api, superadmin, fb_admin, teams, venue):
    score_only = make_match(teams[0], teams[1], venue, superadmin, coverage_tier="SCORE_ONLY")
    results_only = make_match(teams[2], teams[3], venue, superadmin, coverage_tier="RESULTS_ONLY")

    d = api().get(f"/api/v1/matches/{score_only.id}/").data
    assert d["events"] is None and d["lineups"] is not None and d["clock"] is None
    api(fb_admin).post(f"/api/v1/matches/{score_only.id}/status/", {"status": "LIVE"})
    assert not MatchClock.objects.filter(match=score_only).exists()
    r = api(fb_admin).put(f"/api/v1/matches/{score_only.id}/score/", {"home_score": 2, "away_score": 1})
    assert r.status_code == 200 and r.data["score"]["home"] == 2
    assert api(fb_admin).post(f"/api/v1/matches/{score_only.id}/events/", {
        "event_type": et(teams[0].sport, "GOAL").id, "team": teams[0].id}).status_code == 400

    d = api().get(f"/api/v1/matches/{results_only.id}/").data
    assert d["score"] is None and d["lineups"] is None and d["events"] is None
    r = api(fb_admin).post(f"/api/v1/matches/{results_only.id}/status/", {"status": "LIVE"})
    assert r.status_code == 400
    r = api(fb_admin).put(f"/api/v1/matches/{results_only.id}/score/",
                          {"home_score": 0, "away_score": 3, "finish": True})
    assert r.status_code == 200 and r.data["status"] == "FINISHED"
    assert api().get(f"/api/v1/matches/{results_only.id}/").data["score"]["away"] == 3


def test_full_live_score_cannot_be_typed_in(api, match, fb_admin):
    r = api(fb_admin).put(f"/api/v1/matches/{match.id}/score/", {"home_score": 5, "away_score": 0})
    assert r.status_code == 400


def test_status_transitions(api, match, fb_admin, fb_reporter):
    assert api(fb_reporter).post(f"/api/v1/matches/{match.id}/status/",
                                 {"status": "POSTPONED"}).status_code == 403
    assert api(fb_admin).post(f"/api/v1/matches/{match.id}/status/",
                              {"status": "FINISHED"}).status_code == 400
    r = api(fb_admin).post(f"/api/v1/matches/{match.id}/status/", {"status": "POSTPONED"})
    assert r.data["status"] == "POSTPONED"
    r = api(fb_admin).post(f"/api/v1/matches/{match.id}/status/",
                           {"status": "SCHEDULED", "scheduled_at": "2026-07-01T15:00:00Z"})
    assert r.data["status"] == "SCHEDULED" and r.data["scheduled_at"].startswith("2026-07-01")


def test_rules_locked_after_kickoff(api, match, fb_admin, fb_reporter):
    go_live(api, fb_reporter, match)
    r = api(fb_admin).patch(f"/api/v1/matches/{match.id}/", {"period_length_seconds": 100})
    assert r.status_code == 400


def test_match_list_filters(api, match, fb_reporter, teams, venue, superadmin):
    make_match(teams[2], teams[3], venue, superadmin)
    assert api().get("/api/v1/matches/?sport=football").data["count"] == 2
    assert api().get(f"/api/v1/matches/?team={teams[0].slug}").data["count"] == 1
    assert api().get("/api/v1/matches/?status=LIVE").data["count"] == 0
    assert api().get("/api/v1/matches/?date=2026-06-01").data["count"] == 2
    assert api(fb_reporter).get("/api/v1/matches/?assigned=me").data["count"] == 1
    assert api().get("/api/v1/matches/?friendly=true").data["count"] == 1


def test_sent_off_player_takes_no_further_part(api, match, fb_reporter, football, teams):
    lions = teams[0]
    rep = api(fb_reporter)
    for t in teams[:2]:
        assert rep.put(f"/api/v1/matches/{match.id}/lineups/", lineup_payload(t)).status_code == 200
    go_live(api, fb_reporter, match)
    url = f"/api/v1/matches/{match.id}/events/"

    def card(code, player):
        return rep.post(url, {"event_type": et(football, code).id, "team": lions.id,
                              "player": player.id, "period": 1, "clock_seconds": 600})

    red_player, booked = lions.roster[3], lions.roster[4]
    red = card("RED_CARD", red_player)
    assert red.status_code == 201
    again = card("RED_CARD", red_player)
    assert again.status_code == 400 and "sent off" in str(again.data["player"])
    assert card("YELLOW_CARD", red_player).status_code == 400
    goal = rep.post(url, {"event_type": et(football, "GOAL").id, "team": lions.id,
                          "player": lions.roster[9].id, "related_player": red_player.id,
                          "period": 1, "clock_seconds": 700})
    assert goal.status_code == 400 and "related_player" in goal.data

    # A second yellow is a sending-off too.
    assert card("YELLOW_CARD", booked).status_code == 201
    assert card("YELLOW_CARD", booked).status_code == 201
    assert card("YELLOW_CARD", booked).status_code == 400

    panel = rep.get(f"/api/v1/matches/{match.id}/control-panel/").data["teams"]["home"]
    assert panel["sent_off"] == sorted([red_player.id, booked.id])
    on_pitch = {p["id"] for p in panel["on_court"] + panel["bench"]}
    assert red_player.id not in on_pitch and booked.id not in on_pitch

    # Voiding the mistaken red card brings the player back.
    assert rep.post(f"{url}{red.data['id']}/void/").status_code == 200
    assert card("YELLOW_CARD", red_player).status_code == 201


def test_basketball_player_fouls_out_after_five(api, basketball, bb_admin, superadmin, venue):
    home = make_team(basketball, "Hoopers", superadmin, players=8)
    away = make_team(basketball, "Dunkers", superadmin, players=8)
    match = make_match(home, away, venue, bb_admin)
    rep = api(superadmin)
    for t in (home, away):
        r = rep.put(f"/api/v1/matches/{match.id}/lineups/", lineup_payload(t, starters=5, bench=3))
        assert r.status_code == 200, r.data
    go_live(api, superadmin, match)
    url = f"/api/v1/matches/{match.id}/events/"
    fouler, sub_in = home.roster[0], home.roster[5]

    def post(code, player, related=None):
        data = {"event_type": et(basketball, code).id, "team": home.id, "player": player.id,
                "period": 1, "clock_seconds": 100}
        if related is not None:
            data["related_player"] = related.id
        return rep.post(url, data)

    for _ in range(5):
        assert post("FOUL", fouler).status_code == 201
    sixth = post("FOUL", fouler)
    assert sixth.status_code == 400 and "fouled out" in str(sixth.data["player"])
    assert post("POINTS_2", fouler).status_code == 400

    panel = rep.get(f"/api/v1/matches/{match.id}/control-panel/").data["teams"]["home"]
    assert panel["sent_off"] == [fouler.id]
    assert fouler.id in {p["id"] for p in panel["on_court"]}   # on court until replaced

    # The fouled-out player can still be substituted off, but can't come back on.
    assert post("SUBSTITUTION", fouler, sub_in).status_code == 201
    panel = rep.get(f"/api/v1/matches/{match.id}/control-panel/").data["teams"]["home"]
    assert fouler.id not in {p["id"] for p in panel["on_court"] + panel["bench"]}
    assert post("SUBSTITUTION", sub_in, fouler).status_code == 400
