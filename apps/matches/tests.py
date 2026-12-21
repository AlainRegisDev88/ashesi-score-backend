from django.utils import timezone

from core.models import AuditLog
from matches.models import Match, MatchClock


def post_event(client, match, event_type, team, player=None, related=None, period=1, clock=600):
    data = {"match": match.pk, "event_type": event_type.pk, "team": team.pk}
    if player:
        data["player"] = player.pk
    if related:
        data["related_player"] = related.pk
    if period is not None:
        data.update(period=period, clock_seconds=clock)
    return client.post("/api/v1/matches/events/", data)


def test_match_list_and_detail_are_public(api, match):
    listing = api.get("/api/v1/matches/matches/")
    assert listing.status_code == 200
    assert "events" not in listing.data["results"][0]
    detail = api.get(f"/api/v1/matches/matches/{match.pk}/")
    assert detail.status_code == 200
    assert detail.data["events"] == []


def test_new_match_copies_rules_from_competition(admin_client, competition, teams, venue):
    competition.period_length_seconds = 1800  # e.g. a shorter-halves league
    competition.save()
    response = admin_client.post("/api/v1/matches/matches/", {
        "sport": competition.sport_id, "competition": competition.pk, "home_team": teams[0].pk,
        "away_team": teams[1].pk, "venue": venue.pk, "scheduled_at": timezone.now().isoformat(),
    })
    assert response.status_code == 201, response.data
    assert Match.objects.get(pk=response.data["id"]).period_length_seconds == 1800


def test_team_cannot_play_itself(admin_client, competition, teams, venue):
    response = admin_client.post("/api/v1/matches/matches/", {
        "sport": competition.sport_id, "home_team": teams[0].pk, "away_team": teams[0].pk,
        "venue": venue.pk, "scheduled_at": timezone.now().isoformat(),
    })
    assert response.status_code == 400


def test_going_live_creates_clock_and_finishing_stamps_time(admin_client, match):
    url = f"/api/v1/matches/matches/{match.pk}/"
    assert admin_client.patch(url, {"status": "LIVE"}).status_code == 200
    match.refresh_from_db()
    assert match.started_at is not None
    assert MatchClock.objects.filter(match=match).exists()
    assert admin_client.patch(url, {"status": "FINISHED"}).status_code == 200
    match.refresh_from_db()
    assert match.finished_at is not None


def test_events_drive_the_score(admin_client, match, teams, players, event_types):
    home, away = teams
    scorer, assister = players[home.pk]
    response = post_event(admin_client, match, event_types["goal"], home, scorer, assister)
    assert response.status_code == 201, response.data
    assert response.data["player_name"] == scorer.full_name
    # An own goal by an away player counts for the home team.
    post_event(admin_client, match, event_types["own_goal"], away, players[away.pk][0])
    match.refresh_from_db()
    assert (match.home_score, match.away_score) == (2, 0)

    void = admin_client.post(f"/api/v1/matches/events/{response.data['id']}/void/")
    assert void.status_code == 200
    match.refresh_from_db()
    assert (match.home_score, match.away_score) == (1, 0)
    assert AuditLog.objects.filter(action="VOID").count() == 1


def test_events_cannot_be_deleted(admin_client, match, teams, players, event_types):
    event = post_event(admin_client, match, event_types["yellow"], teams[0], players[teams[0].pk][0])
    assert admin_client.delete(f"/api/v1/matches/events/{event.data['id']}/").status_code == 405


def test_player_must_be_in_the_team_squad(admin_client, match, teams, players, event_types):
    away_player = players[teams[1].pk][0]
    response = post_event(admin_client, match, event_types["goal"], teams[0], away_player)
    assert response.status_code == 400


def test_shootout_kicks_feed_shootout_score(admin_client, match, teams, players, event_types):
    home = teams[0]
    response = post_event(admin_client, match, event_types["shootout_scored"], home, players[home.pk][0], period=None)
    assert response.status_code == 201, response.data
    match.refresh_from_db()
    assert (match.home_score, match.home_shootout_score, match.away_shootout_score) == (0, 1, 0)


def test_lineup_entry_shows_player_name(admin_client, match, teams, players):
    player = players[teams[0].pk][0]
    response = admin_client.post("/api/v1/matches/lineups/", {
        "match": match.pk, "team": teams[0].pk, "player": player.pk, "is_starter": True,
    })
    assert response.status_code == 201, response.data
    assert response.data["player_name"] == player.full_name


def test_clock_start_pause_and_correct(admin_client, match):
    admin_client.patch(f"/api/v1/matches/matches/{match.pk}/", {"status": "LIVE"})
    base = f"/api/v1/matches/clocks/{match.pk}"
    assert admin_client.post(f"{base}/start/").data["is_running"] is True
    assert admin_client.post(f"{base}/pause/").data["is_running"] is False
    corrected = admin_client.post(f"{base}/correct/", {"elapsed_seconds": 1500, "added_time_seconds": 120})
    assert corrected.status_code == 200, corrected.data
    assert corrected.data["elapsed_seconds"] == 1500
    assert AuditLog.objects.filter(entity_type="matches.MatchClock").count() == 1


def test_reporter_assignment_records_assigner(admin_client, match, reporter, super_admin):
    response = admin_client.post("/api/v1/matches/reporters/", {"match": match.pk, "user": reporter.pk})
    assert response.status_code == 201, response.data
    assert response.data["assigned_by"] == super_admin.pk
