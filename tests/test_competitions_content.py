import pytest

from competitions.models import Competition
from conftest import finished, make_user
from content.models import NewsArticle

pytestmark = pytest.mark.django_db


def test_admin_creates_competition_with_sport_defaults(api, fb_admin, football):
    r = api(fb_admin).post("/api/v1/competitions/", {
        "sport": football.id, "name": "Inter-year Cup", "competition_type": "CUP",
        "start_date": "2026-09-01", "end_date": "2026-11-30", "shootout_enabled": True,
        "extra_time_enabled": True})
    assert r.status_code == 201, r.data
    assert r.data["points_for_win"] == 3 and r.data["points_for_draw"] == 1
    assert r.data["shootout_enabled"] is True and r.data["period_length_seconds"] == 2700
    comp = Competition.objects.get(pk=r.data["id"])
    assert list(comp.ranking_rules.values_list("criterion", flat=True))[0] == "POINTS"


def test_admin_cannot_touch_other_sport(api, bb_admin, fb_admin, football, league, teams):
    r = api(bb_admin).post("/api/v1/competitions/", {
        "sport": football.id, "name": "X", "competition_type": "LEAGUE",
        "start_date": "2026-01-01", "end_date": "2026-02-01"})
    assert r.status_code == 403
    assert api(bb_admin).patch(f"/api/v1/competitions/{league.id}/", {"name": "Y"}).status_code == 403
    assert api(fb_admin).patch(f"/api/v1/competitions/{league.id}/", {"name": "Y"}).status_code == 200


def test_register_teams_and_stages(api, fb_admin, football, basketball, superadmin, teams):
    comp = api(fb_admin).post("/api/v1/competitions/", {
        "sport": football.id, "name": "Cup", "competition_type": "CUP",
        "start_date": "2026-09-01", "end_date": "2026-11-30"}).data
    c = api(fb_admin)
    assert c.post("/api/v1/competition-teams/", {"competition": comp["id"], "team": teams[0].id}).status_code == 201
    from conftest import make_team
    hoops = make_team(basketball, "Hoops", superadmin, players=1)
    r = c.post("/api/v1/competition-teams/", {"competition": comp["id"], "team": hoops.id})
    assert r.status_code == 400
    stage = c.post("/api/v1/stages/", {"competition": comp["id"], "name": "Groups",
                                       "stage_type": "GROUP", "sequence": 1}).data
    group = c.post("/api/v1/stage-groups/", {"stage": stage["id"], "name": "Group A"}).data
    assert c.post("/api/v1/stage-group-teams/", {"group": group["id"], "team": teams[0].id}).status_code == 201
    r = c.post("/api/v1/stage-group-teams/", {"group": group["id"], "team": teams[1].id})
    assert r.status_code == 400  # not registered in the competition
    r = c.post("/api/v1/stages/", {"competition": comp["id"], "name": "Final", "stage_type": "GROUP",
                                   "sequence": 2, "two_legged": True})
    assert r.status_code == 400
    detail = api().get(f"/api/v1/competitions/{comp['id']}/").data
    assert len(detail["teams"]) == 1 and detail["stages"][0]["groups"][0]["name"] == "Group A"


def test_news_visibility_and_scope(api, fb_reporter, fb_admin, bb_admin, superadmin, football, basketball):
    rep = api(fb_reporter)
    draft = rep.post("/api/v1/news/", {"sport": football.id, "title": "Derby preview",
                                       "slug": "derby-preview", "body": "..."})
    assert draft.status_code == 201 and draft.data["published_at"] is None
    assert api().get("/api/v1/news/").data["count"] == 0          # drafts are hidden
    assert rep.get("/api/v1/news/").data["count"] == 1             # but staff see them
    assert rep.post("/api/v1/news/", {"sport": basketball.id, "title": "x", "slug": "x",
                                      "body": "."}).status_code == 400
    assert rep.post("/api/v1/news/", {"title": "General", "slug": "g", "body": "."}).status_code == 400
    pub = rep.patch("/api/v1/news/derby-preview/", {"status": "PUBLISHED"})
    assert pub.data["published_at"] is not None
    assert api().get("/api/v1/news/?sport=football").data["count"] == 1
    assert api(bb_admin).patch("/api/v1/news/derby-preview/", {"title": "Hack"}).status_code == 403
    assert api(fb_admin).patch("/api/v1/news/derby-preview/", {"title": "Edited"}).status_code == 200
    g = api(superadmin).post("/api/v1/news/", {"title": "Sports week", "slug": "sports-week",
                                               "body": ".", "status": "PUBLISHED"})
    assert g.status_code == 201
    assert api().get("/api/v1/news/?sport=general").data["count"] == 1
    assert NewsArticle.objects.count() == 2


def test_awards(api, fb_admin, bb_admin, league, teams, venue):
    m = finished(teams[0], teams[1], venue, fb_admin, league, 1, 0)
    player = teams[0].roster[9]
    r = api(fb_admin).post("/api/v1/awards/", {"title": "Player of the match", "award_type": "MATCH",
                                               "match": m.id, "player": player.id})
    assert r.status_code == 201, r.data
    assert api(bb_admin).post("/api/v1/awards/", {"title": "x", "award_type": "MATCH", "match": m.id,
                                                  "player": player.id}).status_code == 400
    bad = api(fb_admin).post("/api/v1/awards/", {"title": "x", "award_type": "COMPETITION",
                                                 "match": m.id, "player": player.id})
    assert bad.status_code == 400
    assert api().get(f"/api/v1/awards/?player={player.id}").data["count"] == 1
    assert api().get("/api/v1/awards/?sport=football").data["count"] == 1


def test_audit_log_super_admin_only(api, superadmin, fb_admin):
    assert api(fb_admin).get("/api/v1/audit-logs/").status_code == 403
    assert api(superadmin).get("/api/v1/audit-logs/").status_code == 200


def test_reporter_cannot_create_competition(api, football):
    rep = make_user("r2@ashesi.test", "REPORTER", football)
    r = api(rep).post("/api/v1/competitions/", {
        "sport": football.id, "name": "X", "competition_type": "LEAGUE",
        "start_date": "2026-01-01", "end_date": "2026-02-01"})
    assert r.status_code == 403
