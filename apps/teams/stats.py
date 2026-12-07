"""Derived player and team stats (Data Model v2.0 section 6, v3.0 12.5).

Nothing here is stored: it's all calculated from FINISHED matches and
non-voided events, so it can never go stale.
"""

from collections import Counter

from django.db.models import Q

from matches import participation
from matches.models import LineupEntry, Match, MatchEvent

FINISHED = Match.Status.FINISHED


def player_stats(player, competition_id=None, team_id=None, include_friendlies=True):
    match_q = Q(match__status=FINISHED)
    if competition_id:
        match_q &= Q(match__competition_id=competition_id)
    elif not include_friendlies:
        match_q &= Q(match__competition__isnull=False)

    events = MatchEvent.objects.filter(match_q, is_voided=False).select_related(
        "event_type", "match__sport")
    own = events.filter(player=player)
    related = events.filter(related_player=player)
    lineups = LineupEntry.objects.filter(match_q, player=player).select_related(
        "match__sport", "position")
    if team_id:
        own = own.filter(team_id=team_id)
        related = related.filter(team_id=team_id)
        lineups = lineups.filter(team_id=team_id)

    goals = points = own_goals = 0
    by_type, assists_by_type = Counter(), Counter()
    for e in own:
        et = e.event_type
        if et.credits_opponent:
            own_goals += 1
        elif et.points > 0 and not et.is_shootout:
            goals += 1
            points += et.points
        if et.related_player_role != "PLAYER_IN" and not et.is_shootout:
            by_type[et.code] += 1
    for e in related:
        if e.event_type.related_player_role == "ASSIST":
            assists_by_type[e.event_type.code] += 1

    # Every finished match the player took part in: in the lineup, or named in an event.
    matches = {le.match_id: le.match for le in lineups}
    for e in list(own) + list(related):
        matches.setdefault(e.match_id, e.match)
    keepers = {le.match_id for le in lineups if le.is_starter and le.position
               and le.position.code == "GK"}

    seconds = sets_played = starts = sub_apps = clean_sheets = pm = 0
    has_pm = False
    for match_id, match in matches.items():
        match_events = list(match.events.filter(is_voided=False).select_related("event_type"))
        played = participation.minutes(match, match_events).get(player.id)
        if played is None:  # named in an event but no lineup: counts as an appearance only
            continue
        if played["started"]:
            starts += 1
        else:
            sub_apps += 1
        seconds += played["seconds"] or 0
        sets_played += played["sets"] or 0
        if match.sport.slug == "basketball":
            has_pm = True
            pm += participation.plus_minus(match, match_events).get(player.id, 0)
        if match_id in keepers and played["subbed_off"] is None and not played["sent_off"] \
                and participation.conceded_while_on(match, match_events).get(player.id) == 0:
            clean_sheets += 1

    return {
        "player": player.slug,
        "filters": {"competition": competition_id, "team": team_id,
                    "include_friendlies": include_friendlies},
        "appearances": len(matches),
        "starts": starts,
        "sub_appearances": sub_apps,
        "minutes_played": seconds // 60,
        "sets_played": sets_played,
        "goals": goals,
        "points": points,
        "assists": sum(assists_by_type.values()),
        "own_goals": own_goals,
        "clean_sheets": clean_sheets,
        "plus_minus": pm if has_pm else None,
        "by_event_type": dict(by_type),
        "assists_by_type": dict(assists_by_type),
    }


def team_stats(team, competition_id=None):
    matches = Match.objects.filter(Q(home_team=team) | Q(away_team=team), status=FINISHED)
    if competition_id:
        matches = matches.filter(competition_id=competition_id)
    played = won = drawn = lost = score_for = score_against = 0
    for m in matches:
        played += 1
        home = m.home_team_id == team.id
        score_for += m.home_score if home else m.away_score
        score_against += m.away_score if home else m.home_score
        winner = m.winner_id
        if winner is None:
            drawn += 1
        elif winner == team.id:
            won += 1
        else:
            lost += 1
    events = MatchEvent.objects.filter(team=team, is_voided=False, match__in=matches,
                                       event_type__is_shootout=False)
    by_type = Counter(events.values_list("event_type__code", flat=True))
    against = MatchEvent.objects.filter(match__in=matches, is_voided=False,
                                        event_type__is_shootout=False).exclude(team=team)
    by_type_against = Counter(against.values_list("event_type__code", flat=True))
    return {
        "team": team.slug,
        "filters": {"competition": competition_id},
        "played": played, "won": won, "drawn": drawn, "lost": lost,
        "score_for": score_for, "score_against": score_against,
        "score_difference": score_for - score_against,
        "by_event_type": dict(by_type),
        "by_event_type_against": dict(by_type_against),
    }


def top_scorers(sport_id=None, competition_id=None, limit=20):
    events = MatchEvent.objects.filter(
        is_voided=False, match__status=FINISHED, player__isnull=False,
        event_type__points__gt=0, event_type__credits_opponent=False,
        event_type__is_shootout=False,
    ).select_related("player", "team", "event_type")
    if competition_id:
        events = events.filter(match__competition_id=competition_id)
    if sport_id:
        events = events.filter(match__sport_id=sport_id)
    table = {}
    for e in events:
        row = table.setdefault(e.player_id, {
            "player": {"id": e.player.id, "slug": e.player.slug,
                       "first_name": e.player.first_name, "last_name": e.player.last_name,
                       "photo": e.player.photo},
            "team": {"id": e.team.id, "slug": e.team.slug, "name": e.team.name},
            "goals": 0, "points": 0,
        })
        row["goals"] += 1
        row["points"] += e.event_type.points
    rows = sorted(table.values(), key=lambda r: (-r["points"], -r["goals"], r["player"]["last_name"]))
    for i, row in enumerate(rows, start=1):
        row["rank"] = i
    return rows[:limit]
