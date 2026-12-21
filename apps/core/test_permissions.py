"""Role scoping from the SRD (section 3, FR11-FR13) and Data Model v2 section 8."""

import datetime

from django.utils import timezone

from core.models import AuditLog
from matches.models import Match, MatchReporter

EVENTS = "/api/v1/matches/events/"


def match_url(match):
    return f"/api/v1/matches/matches/{match.pk}/"


def goal(match, team, player):
    return {
        "match": match.pk,
        "event_type": None,
        "team": team.pk,
        "player": player.pk,
        "period": 1,
        "clock_seconds": 300,
    }


def log_goal(client, match, teams, players, event_types):
    data = goal(match, teams[0], players[teams[0].pk][0])
    data["event_type"] = event_types["goal"].pk
    return client.post(EVENTS, data)


# --- Super Admin-only data --------------------------------------------------


def test_public_cannot_write(client_for, football):
    response = client_for().post(
        "/api/v1/teams/teams/", {"sport": football.pk, "name": "X", "short_name": "X", "slug": "x"}
    )
    assert response.status_code == 401


def test_only_super_admin_manages_teams(client_for, football, football_admin, reporter, super_admin):
    data = {"sport": football.pk, "name": "New FC", "short_name": "NEW", "slug": "new-fc"}
    assert client_for(reporter).post("/api/v1/teams/teams/", data).status_code == 403
    assert client_for(football_admin).post("/api/v1/teams/teams/", data).status_code == 403
    assert client_for(super_admin).post("/api/v1/teams/teams/", data).status_code == 201


def test_users_and_audit_log_are_super_admin_only(client_for, football_admin):
    client = client_for(football_admin)
    assert client.get("/api/v1/accounts/users/").status_code == 403
    assert client.get("/api/v1/core/audit-logs/").status_code == 403
    assert client.get("/api/v1/accounts/users/me/").status_code == 200


def test_writes_are_audited_without_passwords(client_for, super_admin, football):
    client = client_for(super_admin)
    client.post(
        "/api/v1/accounts/users/",
        {
            "email": "x@example.com",
            "password": "a-strong-pass-99",
            "role": "REPORTER",
            "sport": football.pk,
        },
    )
    entry = AuditLog.objects.get(entity_type="accounts.User", action="CREATE")
    assert entry.user == super_admin
    assert "password" not in entry.changes["after"]


def test_deleting_a_team_with_history_is_refused(client_for, super_admin, match, teams):
    response = client_for(super_admin).delete(f"/api/v1/teams/teams/{teams[0].slug}/")
    assert response.status_code == 409


# --- Competitions: Admin of the sport ----------------------------------------


def test_admin_creates_competitions_only_for_their_sport(client_for, football, football_admin, basketball_admin):
    data = {"sport": football.pk, "name": "Cup", "start_date": "2026-09-01", "end_date": "2026-10-01"}
    assert client_for(basketball_admin).post("/api/v1/competitions/competitions/", data).status_code == 403
    assert client_for(football_admin).post("/api/v1/competitions/competitions/", data).status_code == 201


def test_admin_cannot_move_competition_to_another_sport(client_for, competition, basketball, football_admin):
    url = f"/api/v1/competitions/competitions/{competition.pk}/"
    response = client_for(football_admin).patch(url, {"sport": basketball.pk})
    assert response.status_code == 403


def test_admin_registers_teams_in_own_competition(client_for, competition, football, football_admin, basketball_admin):
    from teams.models import Team

    team = Team.objects.create(sport=football, name="Third", short_name="THI", slug="third")
    data = {"competition": competition.pk, "team": team.pk}
    assert client_for(basketball_admin).post("/api/v1/competitions/competition-teams/", data).status_code == 403
    assert client_for(football_admin).post("/api/v1/competitions/competition-teams/", data).status_code == 201


# --- Matches -----------------------------------------------------------------


def new_match_data(competition, teams, venue):
    return {
        "sport": competition.sport_id,
        "competition": competition.pk,
        "home_team": teams[0].pk,
        "away_team": teams[1].pk,
        "venue": venue.pk,
        "scheduled_at": timezone.now().isoformat(),
    }


def test_admin_schedules_matches_reporter_cannot(client_for, competition, teams, venue, football_admin, reporter):
    data = new_match_data(competition, teams, venue)
    assert client_for(reporter).post("/api/v1/matches/matches/", data).status_code == 403
    response = client_for(football_admin).post("/api/v1/matches/matches/", data)
    assert response.status_code == 201
    assert Match.objects.get(pk=response.data["id"]).created_by == football_admin


def test_reporter_needs_assignment_to_log_events(client_for, match, teams, players, event_types, reporter):
    client = client_for(reporter)
    assert log_goal(client, match, teams, players, event_types).status_code == 403
    MatchReporter.objects.create(match=match, user=reporter, assigned_by=reporter)
    assert log_goal(client, match, teams, players, event_types).status_code == 201


def test_admin_reports_any_match_of_their_sport(
    client_for, match, teams, players, event_types, football_admin, basketball_admin
):
    assert log_goal(client_for(basketball_admin), match, teams, players, event_types).status_code == 403
    assert log_goal(client_for(football_admin), match, teams, players, event_types).status_code == 201


def test_assigned_reporter_may_only_change_status(client_for, match, reporter):
    MatchReporter.objects.create(match=match, user=reporter, assigned_by=reporter)
    client = client_for(reporter)
    assert client.patch(match_url(match), {"scheduled_at": "2026-12-25T15:00:00Z"}).status_code == 403
    assert client.patch(match_url(match), {"status": "LIVE"}).status_code == 200


def test_reporter_cannot_drive_clock_of_unassigned_match(client_for, match, reporter, football_admin):
    client_for(football_admin).patch(match_url(match), {"status": "LIVE"})
    url = f"/api/v1/matches/clocks/{match.pk}/start/"
    assert client_for(reporter).post(url).status_code == 403
    assert client_for(football_admin).post(url).status_code == 200


def test_rules_are_locked_after_kickoff(client_for, match, football_admin, super_admin):
    admin = client_for(football_admin)
    assert admin.patch(match_url(match), {"period_length_seconds": 2400}).status_code == 200
    admin.patch(match_url(match), {"status": "LIVE"})
    assert admin.patch(match_url(match), {"period_length_seconds": 2000}).status_code == 403
    assert client_for(super_admin).patch(match_url(match), {"period_length_seconds": 2000}).status_code == 200


def test_finished_match_is_super_admin_only(
    client_for, match, teams, players, event_types, football_admin, super_admin
):
    admin = client_for(football_admin)
    admin.patch(match_url(match), {"status": "FINISHED"})
    assert log_goal(admin, match, teams, players, event_types).status_code == 403
    assert admin.patch(match_url(match), {"status": "LIVE"}).status_code == 403
    assert log_goal(client_for(super_admin), match, teams, players, event_types).status_code == 201


def test_only_sport_admin_assigns_reporters(client_for, match, reporter, basketball_admin, football_admin):
    data = {"match": match.pk, "user": reporter.pk}
    assert client_for(reporter).post("/api/v1/matches/reporters/", data).status_code == 403
    assert client_for(basketball_admin).post("/api/v1/matches/reporters/", data).status_code == 403
    assert client_for(football_admin).post("/api/v1/matches/reporters/", data).status_code == 201


def test_only_super_admin_deletes_matches(client_for, match, football_admin, super_admin):
    assert client_for(football_admin).delete(match_url(match)).status_code == 403
    assert client_for(super_admin).delete(match_url(match)).status_code == 204


# --- News and awards ---------------------------------------------------------


def test_reporter_publishes_news_for_own_sport_only(client_for, reporter, football, basketball):
    client = client_for(reporter)
    article = {"title": "T", "body": "b", "status": "PUBLISHED"}
    assert client.post("/api/v1/content/news/", {**article, "slug": "a", "sport": football.pk}).status_code == 201
    assert client.post("/api/v1/content/news/", {**article, "slug": "b", "sport": basketball.pk}).status_code == 403
    assert client.post("/api/v1/content/news/", {**article, "slug": "c"}).status_code == 403  # general news


def test_awards_follow_the_competition_sport(client_for, competition, teams, reporter, basketball_admin):
    data = {"title": "Champions", "award_type": "COMPETITION", "competition": competition.pk, "team": teams[0].pk}
    assert client_for(basketball_admin).post("/api/v1/content/awards/", data).status_code == 403
    assert client_for(reporter).post("/api/v1/content/awards/", data).status_code == 201


def test_squad_dates_still_validated(client_for, super_admin, players, teams):
    # sanity: super admin writes still go through serializer validation
    current = players[teams[0].pk][0].squad_memberships.get()
    url = f"/api/v1/teams/squads/{current.pk}/"
    response = client_for(super_admin).patch(url, {"end_date": str(datetime.date(2025, 1, 1))})
    assert response.status_code == 400
