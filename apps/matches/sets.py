"""Set-based scoring (volleyball).

A set is won by the first team to reach the set target with a lead of at
least set_win_margin (25 and 2 by default; the deciding set uses its own
target, 15). The match is won by the first team to win sets_to_win sets
(3 in a best of 5). The match score is sets won; PeriodScore rows hold each
set's points.
"""

from dataclasses import dataclass, field


@dataclass
class SetRow:
    period: int
    home: int
    away: int
    is_complete: bool

    @property
    def winner_side(self):
        if not self.is_complete:
            return None
        return "home" if self.home > self.away else "away"


@dataclass
class SetSummary:
    rows: list = field(default_factory=list)
    home_sets: int = 0
    away_sets: int = 0
    current_period: int | None = None  # the set being played; None once decided
    decided: bool = False
    ignored_periods: list = field(default_factory=list)  # points given after the match was decided


def set_is_won(rules, period, home, away):
    target = rules.set_target(period)
    margin = rules.set_win_margin or 1
    return max(home, away) >= target and abs(home - away) >= margin


def summarize(rules, points_by_period):
    """Walk sets in order. points_by_period: {period: (home, away)}.

    Stops at the first set still being played, or when a team has won the
    match. Points listed for later sets are reported in ignored_periods.
    """
    s = SetSummary()
    need = rules.sets_to_win
    last_given = max(points_by_period, default=0)
    period = 1
    while period <= rules.period_count:
        if s.home_sets >= need or s.away_sets >= need:
            s.decided = True
            break
        home, away = points_by_period.get(period, (0, 0))
        won = set_is_won(rules, period, home, away)
        s.rows.append(SetRow(period, home, away, won))
        if not won:
            s.current_period = period
            break
        if home > away:
            s.home_sets += 1
        else:
            s.away_sets += 1
        period += 1
    else:
        s.decided = s.home_sets >= need or s.away_sets >= need
    if s.home_sets >= need or s.away_sets >= need:
        s.decided, s.current_period = True, None
    shown = {r.period for r in s.rows}
    s.ignored_periods = [p for p in range(1, last_given + 1)
                         if p not in shown and any(points_by_period.get(p, (0, 0)))]
    return s


def went_to_deciding_set(match):
    """True when a finished set-based match used every set (a 3-2 in a best of 5)."""
    return match.home_score + match.away_score >= match.period_count
