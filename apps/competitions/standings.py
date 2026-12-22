"""League / group tables (Data Model v2.0 section 6, v3.0 12.4). Computed, never stored."""

from matches.models import Match
from matches.sets import went_to_deciding_set

from .models import CompetitionStage, RankingRule

HIGHER_IS_BETTER = {
    "POINTS": ("points", 1), "WINS": ("won", 1),
    "SCORE_DIFFERENCE": ("score_difference", 1), "SCORE_FOR": ("score_for", 1),
    "SCORE_AGAINST": ("score_against", -1),
    "HEAD_TO_HEAD_POINTS": ("points", 1),
    "HEAD_TO_HEAD_SCORE_DIFFERENCE": ("score_difference", 1),
    "HEAD_TO_HEAD_SCORE_FOR": ("score_for", 1),
    "SET_RATIO": ("_set_ratio", 1),
    "SET_POINTS_RATIO": ("_set_points_ratio", 1),
}


class Points:
    """Table points for a result. Set-based sports can give less for a deciding-set result."""

    def __init__(self, competition):
        self.win = competition.points_for_win
        self.draw = competition.points_for_draw or 0
        self.uses_sets = competition.sport.uses_sets
        self.narrow_win = competition.points_for_narrow_win
        self.narrow_loss = competition.points_for_narrow_loss

    def for_result(self, match, won):
        narrow = self.uses_sets and went_to_deciding_set(match)
        if won:
            return self.narrow_win if narrow and self.narrow_win is not None else self.win
        return self.narrow_loss if narrow and self.narrow_loss is not None else 0


def _ratio(won, lost):
    """won / lost; a team that has lost nothing ranks above every finite ratio."""
    if lost == 0:
        return float("inf") if won else 0.0
    return won / lost


def _blank(uses_sets):
    row = {"played": 0, "won": 0, "drawn": 0, "lost": 0, "score_for": 0,
           "score_against": 0, "score_difference": 0, "points": 0, "form": []}
    if uses_sets:
        row.update({"set_points_for": 0, "set_points_against": 0})
    return row


def _tabulate(team_ids, matches, pts):
    rows = {tid: _blank(pts.uses_sets) for tid in team_ids}
    for m in matches:
        if m.home_team_id not in rows or m.away_team_id not in rows:
            continue
        winner = m.winner_id
        for tid, gf, ga in ((m.home_team_id, m.home_score, m.away_score),
                            (m.away_team_id, m.away_score, m.home_score)):
            r = rows[tid]
            r["played"] += 1
            r["score_for"] += gf
            r["score_against"] += ga
            if pts.uses_sets:
                home = tid == m.home_team_id
                for p in m.period_scores.all():
                    r["set_points_for"] += p.home_points if home else p.away_points
                    r["set_points_against"] += p.away_points if home else p.home_points
            if winner is None:
                r["drawn"] += 1
                r["points"] += pts.draw
                r["form"].append("D")
            elif winner == tid:
                r["won"] += 1
                r["points"] += pts.for_result(m, True)
                r["form"].append("W")
            else:
                r["lost"] += 1
                r["points"] += pts.for_result(m, False)
                r["form"].append("L")
    for r in rows.values():
        r["score_difference"] = r["score_for"] - r["score_against"]
        if pts.uses_sets:
            r["_set_ratio"] = _ratio(r["score_for"], r["score_against"])
            r["_set_points_ratio"] = _ratio(r["set_points_for"], r["set_points_against"])
    return rows


def _rank(team_ids, criteria, rows, matches, pts):
    """Sort by criteria in order; head-to-head criteria use a mini-table of the tied teams."""
    if len(team_ids) <= 1 or not criteria:
        return sorted(team_ids)
    criterion, rest = criteria[0], criteria[1:]
    field, sign = HIGHER_IS_BETTER[criterion]
    if field.startswith("_set") and not pts.uses_sets:
        return _rank(team_ids, rest, rows, matches, pts)  # ratio rules only apply to set sports
    if criterion.startswith("HEAD_TO_HEAD"):
        mini = _tabulate(team_ids, matches, pts)
        value = {tid: mini[tid][field] for tid in team_ids}
    else:
        value = {tid: rows[tid][field] for tid in team_ids}
    buckets = {}
    for tid in team_ids:
        buckets.setdefault(value[tid], []).append(tid)
    ordered = []
    for key in sorted(buckets, key=lambda v: -sign * v):
        ordered.extend(_rank(buckets[key], rest, rows, matches, pts))
    return ordered


def ranking_criteria(competition):
    rules = list(competition.ranking_rules.order_by("priority").values_list("criterion", flat=True))
    if not rules:
        rules = list(RankingRule.objects.filter(sport_id=competition.sport_id)
                     .order_by("priority").values_list("criterion", flat=True))
    return rules or ["POINTS"]


def build_table(competition, teams, matches):
    matches = [m for m in matches if m.status == Match.Status.FINISHED]
    matches.sort(key=lambda m: m.scheduled_at)
    pts = Points(competition)
    team_ids = [t.id for t in teams]
    rows = _tabulate(team_ids, matches, pts)
    criteria = ranking_criteria(competition)
    order = _rank(team_ids, criteria, rows, matches, pts)
    by_id = {t.id: t for t in teams}
    table = []
    for position, tid in enumerate(order, start=1):
        r = rows[tid]
        r["form"] = r["form"][-5:]
        if pts.uses_sets:
            # JSON has no infinity: a team with nothing lost shows null ("max").
            for key in ("set_ratio", "set_points_ratio"):
                value = r.pop("_" + key)
                r[key] = None if value == float("inf") else round(value, 3)
        t = by_id[tid]
        table.append({"position": position,
                      "team": {"id": t.id, "name": t.name, "short_name": t.short_name,
                               "slug": t.slug, "logo": t.logo}, **r})
    return {"criteria": criteria, "unit": "sets" if pts.uses_sets else "points", "rows": table}


def competition_standings(competition):
    """One table per group of every GROUP stage; or one table for a plain league."""
    matches = list(competition.matches.filter(status=Match.Status.FINISHED)
                   .prefetch_related("period_scores"))
    group_stages = competition.stages.filter(stage_type=CompetitionStage.StageType.GROUP)
    tables = []
    if group_stages.exists():
        for stage in group_stages.prefetch_related("groups__group_teams__team"):
            for group in stage.groups.all():
                teams = [gt.team for gt in group.group_teams.all()]
                group_matches = [m for m in matches if m.group_id == group.id]
                tables.append({"stage": {"id": stage.id, "name": stage.name},
                               "group": {"id": group.id, "name": group.name},
                               **build_table(competition, teams, group_matches)})
    elif competition.competition_type == competition.CompetitionType.LEAGUE:
        teams = [ct.team for ct in competition.competition_teams.select_related("team")]
        league_matches = [m for m in matches if m.stage_id is None]
        tables.append({"stage": None, "group": None,
                       **build_table(competition, teams, league_matches)})
    return {"competition": competition.id, "tables": tables}
