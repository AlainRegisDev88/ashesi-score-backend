from django.core.management import call_command
from django.utils import timezone

from matches.models import LineupEntry, Match, MatchEvent
from sports.models import EventType, Sport


def finish(match):
    Match.objects.filter(pk=match.pk).update(status="FINISHED", finished_at=timezone.now())


def event(match, event_type, team, player, user, period=1, clock=600, related=None, voided=False):
    return MatchEvent.objects.create(
        match=match, event_type=event_type, team=team, player=player, related_player=related,
        period=period, clock_seconds=clock, created_by=user, is_voided=voided,
        voided_by=user if voided else None, voided_at=timezone.now() if voided else None,
    )


def test_top_scorers_skip_own_goals_voided_and_unfinished(api, match, teams, players, event_types, super_admin):
    home = teams[0]
    striker, other = players[home.pk]
    event(match, event_types["goal"], home, striker, super_admin)
    event(match, event_types["goal"], home, striker, super_admin, clock=900)
    event(match, event_types["goal"], home, other, super_admin, voided=True)
    event(match, event_types["own_goal"], teams[1], players[teams[1].pk][0], super_admin)
    url = f"/api/v1/competitions/competitions/{match.competition_id}/top-scorers/"
    assert api.get(url).data == []  # match not finished yet
    finish(match)
    data = api.get(url).data
    assert [(row["player_name"], row["goals"]) for row in data] == [(striker.full_name, 2)]


def test_player_stats(api, match, teams, players, event_types, super_admin):
    home = teams[0]
    starter, sub = players[home.pk]
    LineupEntry.objects.create(match=match, team=home, player=starter, is_starter=True)
    LineupEntry.objects.create(match=match, team=home, player=sub, is_starter=False)
    event(match, event_types["goal"], home, starter, super_admin, clock=1200, related=sub)
    event(match, event_types["yellow"], home, starter, super_admin, clock=1500)
    # Starter goes off at 60', sub comes on.
    event(match, event_types["sub"], home, starter, super_admin, period=2, clock=3600, related=sub)
    finish(match)

    starter_stats = api.get(f"/api/v1/teams/players/{starter.slug}/stats/").data
    assert starter_stats["appearances"] == 1 and starter_stats["starts"] == 1
    assert starter_stats["goals"] == 1
    assert starter_stats["minutes_played"] == 60
    assert starter_stats["event_counts"]["YELLOW_CARD"] == 1

    sub_stats = api.get(f"/api/v1/teams/players/{sub.slug}/stats/").data
    assert sub_stats["substitute_appearances"] == 1
    assert sub_stats["assists"] == 1
    assert sub_stats["minutes_played"] == 30  # 60' to 90'


def test_friendlies_filter(api, match, teams, players, event_types, super_admin):
    Match.objects.filter(pk=match.pk).update(competition=None)
    event(match, event_types["goal"], teams[0], players[teams[0].pk][0], super_admin)
    finish(match)
    slug = players[teams[0].pk][0].slug
    assert api.get(f"/api/v1/teams/players/{slug}/stats/").data["goals"] == 1
    assert api.get(f"/api/v1/teams/players/{slug}/stats/?friendlies=false").data["goals"] == 0


def test_results_only_hides_score_until_finished(api, match):
    Match.objects.filter(pk=match.pk).update(coverage_tier="RESULTS_ONLY", home_score=2)
    url = f"/api/v1/matches/matches/{match.pk}/"
    assert api.get(url).data["home_score"] is None
    finish(match)
    assert api.get(url).data["home_score"] == 2


def test_seed_sports_is_idempotent(db):
    call_command("seed_sports")
    call_command("seed_sports")
    assert Sport.objects.count() == 2
    football = Sport.objects.get(slug="football")
    assert football.event_types.get(code="OWN_GOAL").credits_opponent is True
    assert football.ranking_rules.count() == 4
    assert EventType.objects.filter(sport__slug="basketball", code="POINTS_3").get().points == 3
