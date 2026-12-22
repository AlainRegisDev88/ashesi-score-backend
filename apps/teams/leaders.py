"""Player leader rankings per sport, worked out from FINISHED matches and non-voided events.

Volleyball follows the FIVB way of ranking: scorers by total points (attack
kills + blocks + aces), and every other skill as an average per set, because
a match can last 3, 4 or 5 sets. "Sets played" is the sets of the matches a
player appeared in (lineup or any recorded action), as FIVB divides by the
sets of the matches played.
"""

from collections import defaultdict
from dataclasses import dataclass, field

from django.db.models import Q

from matches.models import LineupEntry, Match, MatchEvent

FINISHED = Match.Status.FINISHED


@dataclass(frozen=True)
class Board:
    key: str
    label: str
    unit: str
    codes: frozenset = frozenset()  # actions by the player
    assist_codes: frozenset = frozenset()  # actions where the player is the assisting player
    error_codes: frozenset = frozenset()  # for a success %: codes / (codes + errors)
    per: str | None = None  # None (totals), "set" or "match"
    points: bool = False  # sum event points instead of counting events
    breakdown: tuple = field(default_factory=tuple)


def fs(*codes):
    return frozenset(codes)


LEADERBOARDS = {
    "volleyball": [
        Board("scorers", "Best scorers", "points", fs("ATTACK_KILL", "BLOCK", "ACE"),
              breakdown=("ATTACK_KILL", "BLOCK", "ACE")),
        Board("attackers", "Best attackers", "kills", fs("ATTACK_KILL"), error_codes=fs("ATTACK_ERROR")),
        Board("blockers", "Best blockers", "blocks per set", fs("BLOCK"), per="set"),
        Board("servers", "Best servers", "aces per set", fs("ACE"), error_codes=fs("SERVICE_ERROR"),
              per="set"),
        Board("setters", "Best setters", "assists per set", assist_codes=fs("ATTACK_KILL"), per="set"),
        Board("diggers", "Best diggers", "digs per set", fs("DIG"), per="set"),
        Board("receivers", "Best receivers", "excellent receptions per set", fs("RECEPTION"), per="set"),
    ],
    "football": [
        Board("scorers", "Top scorers", "goals", fs("GOAL")),
        Board("assists", "Most assists", "assists", assist_codes=fs("GOAL")),
        Board("shots", "Shots on target", "shots on target", fs("GOAL", "SHOT_ON_TARGET")),
        Board("saves", "Most saves", "saves", fs("SAVE")),
        Board("cards", "Most cards", "cards", fs("YELLOW_CARD", "RED_CARD"),
              breakdown=("YELLOW_CARD", "RED_CARD")),
    ],
    "basketball": [
        Board("scorers", "Points per game", "points per game", fs("POINTS_1", "POINTS_2", "POINTS_3"),
              per="match", points=True, breakdown=("POINTS_1", "POINTS_2", "POINTS_3")),
        Board("rebounds", "Rebounds per game", "rebounds per game", fs("OFF_REBOUND", "DEF_REBOUND"),
              per="match", breakdown=("OFF_REBOUND", "DEF_REBOUND")),
        Board("assists", "Assists per game", "assists per game",
              assist_codes=fs("POINTS_2", "POINTS_3"), per="match"),
        Board("steals", "Steals per game", "steals per game", fs("STEAL"), per="match"),
        Board("blocks", "Blocks per game", "blocks per game", fs("BLOCK"), per="match"),
        Board("three_pointers", "Most 3-pointers", "3-pointers", fs("POINTS_3"),
              error_codes=fs("MISS_3")),
    ],
}


def boards_for(sport):
    """A sport without its own list gets one board: points from any scoring action."""
    if sport.slug in LEADERBOARDS:
        return LEADERBOARDS[sport.slug]
    from sports.models import EventType
    scoring = EventType.objects.filter(sport=sport, points__gt=0, credits_opponent=False,
                                       is_shootout=False).values_list("code", flat=True)
    return [Board("scorers", "Top scorers", "points", fs(*scoring), points=True)]


def _chip(player, team):
    return {"player": {"id": player.id, "slug": player.slug, "first_name": player.first_name,
                       "last_name": player.last_name, "photo": player.photo},
            "team": {"id": team.id, "slug": team.slug, "name": team.name,
                     "short_name": team.short_name}}


def leaders(sport, competition_id=None, category=None, limit=10):
    boards = boards_for(sport)
    if category:
        boards = [b for b in boards if b.key == category]
    match_q = Q(match__status=FINISHED, match__sport=sport)
    if competition_id:
        match_q &= Q(match__competition_id=competition_id)
    events = list(MatchEvent.objects.filter(match_q, is_voided=False, event_type__is_shootout=False)
                  .select_related("event_type", "player", "related_player", "team", "match"))

    # Where each player appeared, and for which team (latest seen wins).
    appeared = defaultdict(dict)  # player_id -> {match_id: match}
    chips = {}
    for le in LineupEntry.objects.filter(match_q).select_related("player", "team", "match"):
        appeared[le.player_id][le.match_id] = le.match
        chips[le.player_id] = (le.player, le.team)
    for e in events:
        for p in (e.player, e.related_player):
            if p is not None:
                appeared[p.id][e.match_id] = e.match
                chips[p.id] = (p, e.team)

    def sets_of(pid):
        return sum(m.home_score + m.away_score for m in appeared[pid].values())

    out = []
    for b in boards:
        totals, errors = defaultdict(int), defaultdict(int)
        parts = defaultdict(lambda: defaultdict(int))
        for e in events:
            code = e.event_type.code
            if code in b.codes and e.player_id:
                totals[e.player_id] += e.event_type.points if b.points else 1
                if code in b.breakdown:
                    parts[e.player_id][code] += 1
            if code in b.assist_codes and e.related_player_id \
                    and e.event_type.related_player_role == "ASSIST":
                totals[e.related_player_id] += 1
            if code in b.error_codes and e.player_id:
                errors[e.player_id] += 1
        rows = []
        for pid, total in totals.items():
            matches = len(appeared[pid])
            sets = sets_of(pid)
            if b.per == "set":
                value = round(total / sets, 2) if sets else 0.0
            elif b.per == "match":
                value = round(total / matches, 1) if matches else 0.0
            else:
                value = total
            row = {**_chip(*chips[pid]), "value": value, "total": total,
                   "matches_played": matches}
            if sport.uses_sets:
                row["sets_played"] = sets
            if b.error_codes:
                attempts = total + errors[pid]
                row["errors"] = errors[pid]
                row["success_pct"] = round(100 * total / attempts, 1) if attempts else None
            if b.breakdown:
                row["breakdown"] = {code: parts[pid].get(code, 0) for code in b.breakdown}
            rows.append(row)
        rows.sort(key=lambda r: (-r["value"], -r["total"], r["player"]["last_name"]))
        for i, row in enumerate(rows, start=1):
            row["rank"] = i
        out.append({"key": b.key, "label": b.label, "unit": b.unit, "per": b.per,
                    "rows": rows[:limit]})
    return {"sport": sport.slug, "competition": int(competition_id) if competition_id else None,
            "categories": out}
