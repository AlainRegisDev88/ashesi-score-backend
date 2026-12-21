"""
Player statistics, derived from FINISHED matches and non-voided events
(Data Model v2 section 6, v3.0 Addendum 12.5). Nothing is stored.

- Goals/points: events with points > 0 that are not own goals or shootout kicks.
- Assists: events where the player is the related player and the type's role is ASSIST.
- Appearances: matches the player started, or came on in as a substitute.
- Minutes played: from the start (0 for starters, else the time they came on)
  to the time they went off, or the end of the match. Only computed for
  count-up clocks, where clock_seconds is time since kickoff; it is None for
  count-down sports such as basketball.
"""

from collections import Counter

from django.db.models import Count, Max, Q, Sum

from sports.models import EventType

from .models import LineupEntry, Match, MatchEvent

PLAYER_IN = EventType.RelatedPlayerRole.PLAYER_IN
ASSIST = EventType.RelatedPlayerRole.ASSIST

SCORING = Q(event_type__points__gt=0, event_type__credits_opponent=False, event_type__is_shootout=False)


def finished_matches(competition=None, sport=None, include_friendlies=True):
    matches = Match.objects.filter(status=Match.Status.FINISHED)
    if competition is not None:
        matches = matches.filter(competition=competition)
    elif not include_friendlies:
        matches = matches.filter(competition__isnull=False)
    if sport is not None:
        matches = matches.filter(sport=sport)
    return matches


def top_scorers(competition, limit=20):
    rows = (
        MatchEvent.objects.filter(SCORING, is_voided=False, player__isnull=False,
                                  match__in=finished_matches(competition))
        .values("player", "player__first_name", "player__last_name", "player__slug", "team", "team__name")
        .annotate(goals=Sum("event_type__points"), scoring_events=Count("id"))
        .order_by("-goals", "player__last_name", "player__first_name")[:limit]
    )
    return [
        {
            "rank": rank,
            "player": row["player"],
            "player_name": f'{row["player__first_name"]} {row["player__last_name"]}',
            "player_slug": row["player__slug"],
            "team": row["team"],
            "team_name": row["team__name"],
            "goals": row["goals"],
            "scoring_events": row["scoring_events"],
        }
        for rank, row in enumerate(rows, start=1)
    ]


def match_end_seconds(match, max_period, max_clock):
    """Regulation + any extra-time periods played, or the latest event if later."""
    end = match.period_count * match.period_length_seconds
    if max_period and max_period > match.period_count and match.extra_time_period_length_seconds:
        end += (max_period - match.period_count) * match.extra_time_period_length_seconds
    return max(end, max_clock or 0)


def player_stats(player, competition=None, team=None, sport=None, include_friendlies=True):
    matches = finished_matches(competition, sport, include_friendlies)
    lineups = LineupEntry.objects.filter(player=player, match__in=matches)
    events = MatchEvent.objects.filter(match__in=matches, is_voided=False).select_related("event_type")
    if team is not None:
        lineups = lineups.filter(team=team)
        events = events.filter(team=team)

    own = list(events.filter(player=player))
    subs_on = {e.match_id: e for e in events.filter(related_player=player, event_type__related_player_role=PLAYER_IN)}
    subs_off = {e.match_id: e for e in own if e.event_type.related_player_role == PLAYER_IN}
    starts = set(lineups.filter(is_starter=True).values_list("match_id", flat=True))
    appeared = starts | set(subs_on)

    minutes = 0
    minutes_known = True
    if appeared:
        bounds = {
            row["match"]: row
            for row in MatchEvent.objects.filter(match__in=appeared, is_voided=False)
            .values("match").annotate(max_period=Max("period"), max_clock=Max("clock_seconds"))
        }
        for match in Match.objects.filter(pk__in=appeared).select_related("sport"):
            if match.sport.clock_direction != "UP":
                minutes_known = False
                continue
            b = bounds.get(match.pk, {})
            start = 0 if match.pk in starts else subs_on[match.pk].clock_seconds or 0
            off = subs_off.get(match.pk)
            end = off.clock_seconds if off else match_end_seconds(match, b.get("max_period"), b.get("max_clock"))
            minutes += max(end - start, 0)

    counts = Counter(e.event_type.code for e in own if not e.event_type.is_shootout)
    return {
        "player": player.pk,
        "player_name": player.full_name,
        "appearances": len(appeared),
        "starts": len(starts),
        "substitute_appearances": len(appeared - starts),
        "goals": sum(e.event_type.points for e in own
                     if e.event_type.points > 0 and not e.event_type.credits_opponent
                     and not e.event_type.is_shootout),
        "assists": events.filter(related_player=player, event_type__related_player_role=ASSIST).count(),
        "own_goals": sum(1 for e in own if e.event_type.credits_opponent),
        "minutes_played": minutes // 60 if minutes_known else None,
        "event_counts": dict(sorted(counts.items())),
    }
