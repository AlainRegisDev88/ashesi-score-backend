"""Derived player and team stats (Data Model v2.0 section 6, v3.0 12.5).

Nothing here is stored: it's all calculated from FINISHED matches and
non-voided events, so it can never go stale.
"""

from collections import Counter, defaultdict

from django.db.models import Q

from matches.models import LineupEntry, Match, MatchEvent

FINISHED = Match.Status.FINISHED


def _period_offset(match, period):
    regulation = match.period_count
    if period <= regulation:
        return (period - 1) * match.period_length_seconds
    et = match.extra_time_period_length_seconds or 0
    return regulation * match.period_length_seconds + (period - regulation - 1) * et


def _period_length(match, period):
    if period <= match.period_count:
        return match.period_length_seconds
    return match.extra_time_period_length_seconds or 0


def _absolute_seconds(match, period, clock_seconds):
    return _period_offset(match, period) + min(clock_seconds, _period_length(match, period))


def _match_length_seconds(match, last_period):
    periods = max(match.period_count, last_period or 0)
    return _period_offset(match, periods) + _period_length(match, periods)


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
    lineups = LineupEntry.objects.filter(match_q, player=player).select_related("match__sport")
    if team_id:
        own = own.filter(team_id=team_id)
        related = related.filter(team_id=team_id)
        lineups = lineups.filter(team_id=team_id)

    goals = points = own_goals = 0
    by_type = Counter()
    for e in own:
        et = e.event_type
        if et.credits_opponent:
            own_goals += 1
        elif et.points > 0 and not et.is_shootout:
            goals += 1
            points += et.points
        if et.related_player_role != "PLAYER_IN" and not et.is_shootout:
            by_type[et.code] += 1

    assists = sum(1 for e in related if e.event_type.related_player_role == "ASSIST")
    subs_on = {e.match_id: e for e in related if e.event_type.related_player_role == "PLAYER_IN"}
    subs_off = {e.match_id: e for e in own if e.event_type.related_player_role == "PLAYER_IN"}
    starts = {le.match_id: le.match for le in lineups if le.is_starter}

    appeared = dict(starts)
    for match_id, e in subs_on.items():
        appeared.setdefault(match_id, e.match)

    # Minutes played: from kick-off (starter) or coming on, until going off or full time.
    last_periods = defaultdict(int)
    for e in MatchEvent.objects.filter(match_id__in=appeared.keys(), period__isnull=False):
        last_periods[e.match_id] = max(last_periods[e.match_id], e.period)
    seconds = sets_played = 0
    for match_id, match in appeared.items():
        if not match.sport.has_clock:
            # No clock (volleyball): count the sets the player was on court for, by set number.
            first = 1 if match_id in starts else (subs_on[match_id].period or 1)
            last = (match.home_score + match.away_score if match.sport.uses_sets
                    else max(last_periods[match_id], 1))
            if match_id in subs_off and subs_off[match_id].period:
                last = subs_off[match_id].period
            sets_played += max(0, last - first + 1)
            continue
        start = 0 if match_id in starts else _absolute_seconds(
            match, subs_on[match_id].period, subs_on[match_id].clock_seconds)
        end = _match_length_seconds(match, last_periods[match_id])
        if match_id in subs_off and subs_off[match_id].period:
            end = _absolute_seconds(match, subs_off[match_id].period, subs_off[match_id].clock_seconds)
        seconds += max(0, end - start)

    return {
        "player": player.slug,
        "filters": {"competition": competition_id, "team": team_id,
                    "include_friendlies": include_friendlies},
        "appearances": len(appeared),
        "starts": len(starts),
        "minutes_played": seconds // 60,
        "sets_played": sets_played,
        "goals": goals,
        "points": points,
        "assists": assists,
        "own_goals": own_goals,
        "by_event_type": dict(by_type),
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
    return {
        "team": team.slug,
        "filters": {"competition": competition_id},
        "played": played, "won": won, "drawn": drawn, "lost": lost,
        "score_for": score_for, "score_against": score_against,
        "score_difference": score_for - score_against,
        "by_event_type": dict(by_type),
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
