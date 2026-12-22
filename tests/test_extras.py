import datetime as dt

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.utils import timezone

from competitions.models import Competition, CompetitionStage, CompetitionTeam, KnockoutTie
from conftest import PASSWORD, make_match
from matches.models import Match, MatchReporter

pytestmark = pytest.mark.django_db


def test_login_is_rate_limited(api, fb_reporter):
    client = api()
    codes = [client.post("/api/v1/auth/login/", {"email": fb_reporter.email, "password": "wrong"}).status_code
             for _ in range(11)]
    assert codes[:10] == [401] * 10 and codes[10] == 429
    assert client.post("/api/v1/auth/login/", {"email": fb_reporter.email,
                                                "password": PASSWORD}).status_code == 429


def test_dashboard_scoped_by_role(api, superadmin, fb_admin, bb_admin, fb_reporter, teams, venue):
    soon = timezone.now() + dt.timedelta(days=2)
    unassigned = make_match(teams[0], teams[1], venue, fb_admin, when=soon)
    assigned = make_match(teams[2], teams[3], venue, fb_admin, when=soon)
    MatchReporter.objects.create(match=assigned, user=fb_reporter, assigned_by=fb_admin)
    live = make_match(teams[1], teams[2], venue, fb_admin, status="LIVE")

    d = api(fb_admin).get("/api/v1/dashboard/").data
    assert d["counts"]["live_now"] == 1 and d["live"][0]["id"] == live.id
    assert [m["id"] for m in d["unassigned"]] == [unassigned.id]
    assert api(bb_admin).get("/api/v1/dashboard/").data["counts"]["live_now"] == 0
    assert api(superadmin).get("/api/v1/dashboard/?sport=football").data["counts"]["live_now"] == 1
    assert api(superadmin).get("/api/v1/dashboard/?sport=basketball").data["counts"]["live_now"] == 0
    assert api(fb_reporter).get("/api/v1/dashboard/").status_code == 403
    assert api().get("/api/v1/dashboard/").status_code == 401


def test_bracket(api, superadmin, teams, venue, football):
    cup = Competition.objects.create(sport=football, name="Cup", competition_type="CUP",
                                     start_date=dt.date(2026, 1, 1), end_date=dt.date(2026, 2, 1),
                                     points_for_win=3, points_for_draw=1, **football.rules_dict())
    for t in teams:
        CompetitionTeam.objects.create(competition=cup, team=t)
    semis = CompetitionStage.objects.create(competition=cup, name="Semis", stage_type="KNOCKOUT",
                                            sequence=1, two_legged=True)
    final_stage = CompetitionStage.objects.create(competition=cup, name="Final", stage_type="KNOCKOUT",
                                                  sequence=2)
    final = KnockoutTie.objects.create(stage=final_stage, slot=1)
    tie = KnockoutTie.objects.create(stage=semis, slot=1, home_team=teams[0], away_team=teams[1],
                                     advances_to_tie=final, advances_to_slot="HOME")
    leg1 = make_match(teams[0], teams[1], venue, superadmin, cup, stage=semis, knockout_tie=tie, leg_number=1)
    leg1.status, leg1.home_score, leg1.away_score = "FINISHED", 2, 1
    leg1.finished_at = timezone.now()
    leg1.save()
    leg2 = make_match(teams[1], teams[0], venue, superadmin, cup, stage=semis, knockout_tie=tie, leg_number=2,
                      when=timezone.now() + dt.timedelta(days=7))

    b = api().get(f"/api/v1/competitions/{cup.id}/bracket/").data
    assert [s["name"] for s in b["stages"]] == ["Semis", "Final"]
    semi = b["stages"][0]["ties"][0]
    assert semi["aggregate"] == {"home": 2, "away": 1}
    assert [leg["match"] for leg in semi["legs"]] == [leg1.id, leg2.id]
    assert semi["legs"][1]["home_score"] is None
    assert b["stages"][1]["ties"][0]["home_team"] is None


def test_api_docs_are_served(api):
    schema = api().get("/api/v1/schema/")
    assert schema.status_code == 200
    assert b"/api/v1/matches/{id}/clock/" in schema.content
    assert api().get("/api/v1/docs/").status_code == 200


@override_settings(DEBUG=True)
def test_seed_demo_builds_a_consistent_dataset(db):
    call_command("seed_demo", password="Demo-pass-123", stdout=open("/dev/null", "w"))
    assert Match.objects.filter(status="LIVE").count() == 2  # football and volleyball
    assert Match.objects.filter(status="FINISHED").count() == 14
    vb_live = Match.objects.get(status="LIVE", sport__slug="volleyball")
    assert (vb_live.home_score, vb_live.away_score) == (2, 1)
    assert [(p.home_points, p.away_points) for p in vb_live.period_scores.all()][-1] == (14, 10)
    from matches.services import recalculate_score
    for m in Match.objects.filter(status="FINISHED", coverage_tier="FULL_LIVE"):
        before = (m.home_score, m.away_score)
        recalculate_score(m)
        assert (m.home_score, m.away_score) == before
        if m.sport.slug in ("basketball", "volleyball"):
            assert m.home_score != m.away_score
        if m.sport.slug == "volleyball":
            assert max(m.home_score, m.away_score) == 3
    with pytest.raises(CommandError):
        call_command("seed_demo", stdout=open("/dev/null", "w"))


@override_settings(DEBUG=False)
def test_seed_demo_refuses_without_debug(db):
    with pytest.raises(CommandError):
        call_command("seed_demo", stdout=open("/dev/null", "w"))
