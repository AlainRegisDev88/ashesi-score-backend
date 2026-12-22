import datetime as dt

import pytest
from django.db import IntegrityError, transaction

from core.models import AuditLog
from sports.models import EventType, Sport
from teams.models import Player, SquadMembership

pytestmark = pytest.mark.django_db


def test_seed_data_present():
    football = Sport.objects.get(slug="football")
    basketball = Sport.objects.get(slug="basketball")
    assert football.starters_count == 11 and football.points_for_draw == 1
    assert basketball.clock_direction == "DOWN" and basketball.points_for_draw is None
    assert EventType.objects.get(sport=football, code="OWN_GOAL").credits_opponent
    assert set(EventType.objects.filter(sport=basketball).values_list("code", flat=True)) == {
        "POINTS_1", "POINTS_2", "POINTS_3", "FOUL", "SUBSTITUTION", "FT_MISSED", "MISS_2",
        "MISS_3", "OFF_REBOUND", "DEF_REBOUND", "STEAL", "BLOCK", "TURNOVER"}
    assert EventType.objects.get(sport=basketball, code="POINTS_3").related_player_role == "ASSIST"
    assert EventType.objects.filter(sport=football, code__in=[
        "SHOT_ON_TARGET", "SHOT_OFF_TARGET", "SAVE", "CORNER", "FOUL", "OFFSIDE"]).count() == 6


def test_public_can_read_but_not_write(api):
    assert api().get("/api/v1/sports/").status_code == 200
    r = api().get("/api/v1/sports/football/")
    assert r.status_code == 200 and len(r.data["positions"]) == 4
    assert api().post("/api/v1/venues/", {"name": "X", "slug": "x"}).status_code == 401


def test_sport_admin_cannot_create_teams(api, fb_admin, football):
    r = api(fb_admin).post("/api/v1/teams/", {"sport": football.id, "name": "A", "short_name": "A",
                                              "slug": "a"})
    assert r.status_code == 403


def test_super_admin_creates_team_and_it_is_audited(api, superadmin, football):
    r = api(superadmin).post("/api/v1/teams/", {"sport": football.id, "name": "Ashesi FC",
                                                "short_name": "AFC", "slug": "ashesi-fc"})
    assert r.status_code == 201, r.data
    assert AuditLog.objects.filter(entity_type="Team", action="CREATE").count() == 1
    assert api().get("/api/v1/teams/?sport=football").data["count"] == 1
    assert api().get("/api/v1/teams/?sport=basketball").data["count"] == 0


def test_transfer_closes_old_stint_and_opens_new(api, superadmin, teams, football):
    lions, eagles = teams[0], teams[1]
    player = lions.roster[0]
    fw = football.positions.get(code="FW")
    r = api(superadmin).post(f"/api/v1/players/{player.slug}/transfer/", {
        "team": eagles.id, "position": fw.id, "jersey_number": 99, "start_date": "2026-07-01"})
    assert r.status_code == 201, r.data
    stints = list(player.squad_memberships.order_by("start_date"))
    assert [s.team_id for s in stints] == [lions.id, eagles.id]
    assert stints[0].end_date == dt.date(2026, 7, 1) and stints[1].end_date is None
    career = api().get(f"/api/v1/players/{player.slug}/career/")
    assert len(career.data) == 2


def test_transfer_must_start_after_current_stint(api, superadmin, teams, football):
    player = teams[0].roster[0]
    r = api(superadmin).post(f"/api/v1/players/{player.slug}/transfer/", {
        "team": teams[1].id, "position": football.positions.first().id, "start_date": "2025-01-01"})
    assert r.status_code == 400


def test_database_blocks_overlapping_stints(teams, football, superadmin):
    player = teams[0].roster[0]
    current = player.squad_memberships.get()
    current.end_date = dt.date(2026, 6, 1)
    current.save()
    with pytest.raises(IntegrityError), transaction.atomic():
        SquadMembership.objects.create(player=player, team=teams[1], sport=football,
                                       position=current.position, start_date=dt.date(2026, 3, 1),
                                       end_date=dt.date(2026, 4, 1), created_by=superadmin)


def test_database_blocks_duplicate_current_jersey(teams, football, superadmin):
    p = Player.objects.create(first_name="New", last_name="Guy", slug="new-guy")
    with pytest.raises(IntegrityError), transaction.atomic():
        SquadMembership.objects.create(player=p, team=teams[0], sport=football,
                                       position=football.positions.first(), jersey_number=1,
                                       start_date=dt.date(2026, 1, 1), created_by=superadmin)


def test_deleting_team_with_history_returns_409(api, superadmin, teams):
    assert api(superadmin).delete(f"/api/v1/teams/{teams[0].slug}/").status_code == 409


def test_team_squad_endpoint(api, teams):
    r = api().get(f"/api/v1/teams/{teams[0].slug}/squad/")
    assert r.status_code == 200 and len(r.data) == 14
