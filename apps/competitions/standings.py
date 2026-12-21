"""
League tables, derived from FINISHED matches (Data Model v2 section 6,
v3.0 Addendum 12.4). Nothing here is stored, so it can never go stale.

- A win earns the competition's points_for_win, a draw points_for_draw
  (0 when the sport has no draws).
- A shootout decides the winner of a level match, but the score stays as played.
- Ties are broken by the competition's RankingRule rows in priority order.
  Head-to-head criteria are computed among the tied teams only.
"""

from dataclasses import dataclass, field

from .models import RankingRule

DEFAULT_RULES = [
    RankingRule.Criterion.POINTS,
    RankingRule.Criterion.SCORE_DIFFERENCE,
    RankingRule.Criterion.SCORE_FOR,
]


@dataclass
class Row:
    team: object
    played: int = 0
    won: int = 0
    drawn: int = 0
    lost: int = 0
    score_for: int = 0
    score_against: int = 0
    points: int = 0
    form: list = field(default_factory=list)  # last results, oldest first: W/D/L

    @property
    def score_difference(self):
        return self.score_for - self.score_against


def match_outcome(match):
    """'HOME', 'AWAY' or 'DRAW' for a finished match."""
    if match.home_score != match.away_score:
        return "HOME" if match.home_score > match.away_score else "AWAY"
    if match.home_shootout_score is not None and match.home_shootout_score != match.away_shootout_score:
        return "HOME" if match.home_shootout_score > match.away_shootout_score else "AWAY"
    return "DRAW"


def build_rows(teams, matches, points_for_win, points_for_draw):
    rows = {team.pk: Row(team=team) for team in teams}
    for match in matches:
        home, away = rows.get(match.home_team_id), rows.get(match.away_team_id)
        if home is None or away is None:
            continue
        outcome = match_outcome(match)
        for row, scored, conceded, side in (
            (home, match.home_score, match.away_score, "HOME"),
            (away, match.away_score, match.home_score, "AWAY"),
        ):
            row.played += 1
            row.score_for += scored
            row.score_against += conceded
            if outcome == "DRAW":
                row.drawn += 1
                row.points += points_for_draw or 0
                row.form.append("D")
            elif outcome == side:
                row.won += 1
                row.points += points_for_win
                row.form.append("W")
            else:
                row.lost += 1
                row.form.append("L")
    for row in rows.values():
        row.form = row.form[-5:]
    return rows


HEAD_TO_HEAD = {
    RankingRule.Criterion.HEAD_TO_HEAD_POINTS: "points",
    RankingRule.Criterion.HEAD_TO_HEAD_SCORE_DIFFERENCE: "score_difference",
    RankingRule.Criterion.HEAD_TO_HEAD_SCORE_FOR: "score_for",
}


def criterion_values(criterion, rows, matches, points_for_win, points_for_draw):
    """{team_id: value} for the given rows. Higher is better (score against is negated)."""
    C = RankingRule.Criterion
    if criterion in HEAD_TO_HEAD:
        # A mini-table of the matches between the tied teams only.
        tied_ids = {r.team.pk for r in rows}
        h2h = [m for m in matches if m.home_team_id in tied_ids and m.away_team_id in tied_ids]
        mini = build_rows([r.team for r in rows], h2h, points_for_win, points_for_draw)
        attr = HEAD_TO_HEAD[criterion]
        return {team_id: getattr(row, attr) for team_id, row in mini.items()}
    getters = {
        C.POINTS: lambda r: r.points,
        C.WINS: lambda r: r.won,
        C.SCORE_DIFFERENCE: lambda r: r.score_difference,
        C.SCORE_FOR: lambda r: r.score_for,
        C.SCORE_AGAINST: lambda r: -r.score_against,
    }
    if criterion not in getters:
        raise ValueError(f"Unknown ranking criterion: {criterion}")
    return {r.team.pk: getters[criterion](r) for r in rows}


def rank(rows, criteria, matches, points_for_win, points_for_draw):
    """Sort by the first criterion, then break each tied group with the rest."""
    if not criteria or len(rows) <= 1:
        return sorted(rows, key=lambda r: r.team.name)
    criterion, rest = criteria[0], criteria[1:]
    values = criterion_values(criterion, rows, matches, points_for_win, points_for_draw)
    ordered = sorted(rows, key=lambda r: -values[r.team.pk])
    result, group = [], []
    for row in ordered:
        if group and values[row.team.pk] != values[group[0].team.pk]:
            result.extend(rank(group, rest, matches, points_for_win, points_for_draw))
            group = []
        group.append(row)
    result.extend(rank(group, rest, matches, points_for_win, points_for_draw))
    return result


def standings(competition, teams, matches):
    """Ranked table rows as dicts. matches must be FINISHED matches of the table."""
    matches = list(matches)
    rows = build_rows(teams, matches, competition.points_for_win, competition.points_for_draw)
    criteria = [rule.criterion for rule in competition.ranking_rules.all()] or DEFAULT_RULES
    ranked = rank(list(rows.values()), criteria, matches, competition.points_for_win, competition.points_for_draw)
    return [
        {
            "position": position,
            "team": row.team.pk,
            "team_name": row.team.name,
            "team_slug": row.team.slug,
            "played": row.played,
            "won": row.won,
            "drawn": row.drawn,
            "lost": row.lost,
            "score_for": row.score_for,
            "score_against": row.score_against,
            "score_difference": row.score_difference,
            "points": row.points,
            "form": row.form,
        }
        for position, row in enumerate(ranked, start=1)
    ]
