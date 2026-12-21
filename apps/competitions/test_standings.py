from django.utils import timezone

from competitions.models import CompetitionTeam, RankingRule
from competitions.standings import standings
from matches.models import Match
from teams.models import Team


def finished(competition, home, away, hs, as_, venue, user, **extra):
    return Match.objects.create(
        sport=competition.sport, competition=competition, home_team=home, away_team=away,
        venue=venue, scheduled_at=timezone.now(), status="FINISHED", finished_at=timezone.now(),
        home_score=hs, away_score=as_, created_by=user, **extra,
    )


def test_table_points_and_order(api, competition, teams, venue, super_admin, football):
    a, b = teams
    c = Team.objects.create(sport=football, name="Cobras", short_name="COB", slug="cobras")
    CompetitionTeam.objects.create(competition=competition, team=c)
    finished(competition, a, b, 2, 0, venue, super_admin)
    finished(competition, b, c, 1, 1, venue, super_admin)
    finished(competition, c, a, 3, 1, venue, super_admin)
    Match.objects.create(  # not finished: ignored
        sport=football, competition=competition, home_team=a, away_team=c, venue=venue,
        scheduled_at=timezone.now(), created_by=super_admin,
    )

    response = api.get(f"/api/v1/competitions/competitions/{competition.pk}/standings/")
    assert response.status_code == 200
    table = response.data["table"]
    # Cobras 4 pts (+2), Kasapreko 3 pts (0), Highlanders 1 pt (-2)
    assert [row["team_name"] for row in table] == ["Cobras", "Kasapreko", "Highlanders"]
    expected = {"played": 2, "won": 1, "drawn": 1, "lost": 0, "points": 4,
                "score_for": 4, "score_against": 2, "score_difference": 2}
    assert {key: table[0][key] for key in expected} == expected
    assert table[1]["form"] == ["W", "L"]


def test_head_to_head_breaks_ties(competition, teams, venue, super_admin, football):
    a, b = teams
    c = Team.objects.create(sport=football, name="Cobras", short_name="COB", slug="cobras")
    all_teams = [a, b, c]
    competition.ranking_rules.all().delete()
    RankingRule.objects.create(competition=competition, priority=1, criterion="POINTS")
    RankingRule.objects.create(competition=competition, priority=2, criterion="HEAD_TO_HEAD_POINTS")
    # Kasapreko and Highlanders both finish on 4 points. Kasapreko has the
    # better score difference (+4 vs +1), but Highlanders won their meeting.
    finished(competition, a, c, 5, 0, venue, super_admin)
    finished(competition, b, a, 1, 0, venue, super_admin)
    finished(competition, a, c, 0, 0, venue, super_admin)
    finished(competition, b, c, 1, 1, venue, super_admin)
    table = standings(competition, all_teams, Match.objects.filter(status="FINISHED"))
    assert [(r["team_name"], r["points"]) for r in table[:2]] == [("Highlanders", 4), ("Kasapreko", 4)]
    competition.ranking_rules.filter(priority=2).update(criterion="SCORE_DIFFERENCE")
    table = standings(competition, all_teams, Match.objects.filter(status="FINISHED"))
    assert table[0]["team_name"] == "Kasapreko"


def test_shootout_decides_winner_but_score_stays(competition, teams, venue, super_admin):
    a, b = teams
    finished(competition, a, b, 1, 1, venue, super_admin, shootout_enabled=True,
             home_shootout_score=4, away_shootout_score=3)
    table = {row["team_name"]: row for row in standings(competition, teams, Match.objects.all())}
    assert table["Kasapreko"]["won"] == 1 and table["Kasapreko"]["score_difference"] == 0
    assert table["Highlanders"]["lost"] == 1


def test_group_tables(admin_client, api, competition, teams, venue, super_admin):
    stage = competition.stages.create(name="Group Stage", stage_type="GROUP", sequence=1)
    group = stage.groups.create(name="Group A")
    for team in teams:
        group.group_teams.create(team=team)
    finished(competition, teams[0], teams[1], 0, 2, venue, super_admin, stage=stage, group=group)
    data = api.get(f"/api/v1/competitions/competitions/{competition.pk}/standings/").data
    assert data["table"] is None  # staged competition with no league matches
    assert data["groups"][0]["table"][0]["team_name"] == "Highlanders"
    group_data = api.get(f"/api/v1/competitions/stage-groups/{group.pk}/standings/").data
    assert group_data["table"][0]["points"] == 3
