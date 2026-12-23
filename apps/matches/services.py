"""Match business rules (Data Model v2.0 sections 4.13-4.17 and 8).

Every write that touches the score or clock runs inside a transaction holding
row locks on the match (and clock), so two reporters can't race each other.
"""

from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from competitions.models import KnockoutTie
from core.audit import log_action, snapshot
from core.models import AuditLog
from core.permissions import can_report_match, is_admin_of, is_super_admin
from sports.models import CoverageTier
from teams.models import SquadMembership

from . import sets
from .models import LineupEntry, Match, MatchClock, MatchEvent, PeriodScore

Status = Match.Status


# ---------------------------------------------------------------- helpers

def ordinal(n):
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def period_label(match, period):
    if match.sport.uses_sets:
        return f"Set {period}"
    if period > match.period_count:
        return f"Extra time {period - match.period_count}"
    label = match.sport.period_label
    if label.lower() == "quarter":
        return f"Q{period}"
    return f"{ordinal(period)} {label}"


def period_length(match, period):
    if period <= match.period_count:
        return match.period_length_seconds
    return match.extra_time_period_length_seconds or 0


def period_offset(match, period):
    if period <= match.period_count:
        return (period - 1) * match.period_length_seconds
    et = match.extra_time_period_length_seconds or 0
    return match.period_count * match.period_length_seconds + (period - match.period_count - 1) * et


def max_period(match):
    """Highest period allowed, or None for unlimited extra time."""
    if not match.extra_time_enabled:
        return match.period_count
    if match.extra_time_max_periods is None:
        return None
    return match.period_count + match.extra_time_max_periods


def event_time_label(match, period, clock_seconds):
    """45+2' style for count-up sports; 'Q3 04:10' (time remaining) for count-down."""
    if period is None:
        return "Shootout"
    if clock_seconds is None:  # sport with no clock
        return period_label(match, period)
    length = period_length(match, period)
    if match.sport.clock_direction == "DOWN":
        remaining = max(0, length - clock_seconds)
        return f"{period_label(match, period)} {remaining // 60:02d}:{remaining % 60:02d}"
    base_minute = period_offset(match, period) // 60
    if clock_seconds >= length and match.has_stoppage_time:
        extra = (clock_seconds - length) // 60 + 1
        return f"{base_minute + length // 60}+{extra}'"
    return f"{base_minute + clock_seconds // 60 + 1}'"


def clock_state(match, clock, now=None):
    now = now or timezone.now()
    if not match.sport.has_clock:
        period = clock.current_period
        return {
            "has_clock": False,
            "current_period": period,
            "period_label": period_label(match, period),
            "is_extra_time": False,
            "is_running": False,
            "server_time": now,
        }
    elapsed = clock.elapsed_seconds(now)
    period = clock.current_period
    length = period_length(match, period)
    direction = match.sport.clock_direction
    return {
        "has_clock": True,
        "current_period": period,
        "period_label": period_label(match, period),
        "is_extra_time": period > match.period_count,
        "is_running": clock.is_running,
        "clock_direction": direction,
        "period_length_seconds": length,
        "elapsed_seconds": elapsed,
        "display_seconds": elapsed if direction == "UP" else max(0, length - elapsed),
        "match_seconds": period_offset(match, period) + elapsed,
        "added_time_seconds": clock.added_time_seconds,
        "in_stoppage_time": match.has_stoppage_time and elapsed > length,
        "accumulated_seconds": clock.accumulated_seconds,
        "last_started_at": clock.last_started_at,
        "server_time": now,
    }


def lock_match(match_id):
    # of=("self",): lock this match only, not its sport row (which every match shares).
    return get_object_or_404(
        Match.objects.select_for_update(of=("self",)).select_related("sport"), pk=match_id)


def require_reporter(user, match):
    if not can_report_match(user, match):
        if match.status == Status.FINISHED:
            raise PermissionDenied("Only a Super Admin can change a finished match.")
        raise PermissionDenied("You are not assigned to this match.")


def require_admin(user, match):
    if not is_admin_of(user, match.sport_id):
        raise PermissionDenied("Only an Admin of this sport can do that.")
    if match.status == Status.FINISHED and not is_super_admin(user):
        raise PermissionDenied("Only a Super Admin can change a finished match.")


def other_team_id(match, team_id):
    return match.away_team_id if team_id == match.home_team_id else match.home_team_id


def stint_for(player, team, day):
    return (SquadMembership.objects
            .filter(player=player, team=team, start_date__lte=day)
            .exclude(end_date__isnull=False, end_date__lte=day)
            .first())


# ---------------------------------------------------------------- score

def save_period_scores(match, rows):
    """Replace a match's PeriodScore rows. rows: (period, home, away, is_complete)."""
    match.period_scores.all().delete()
    PeriodScore.objects.bulk_create(
        PeriodScore(match=match, period=p, home_points=h, away_points=a, is_complete=done)
        for p, h, a, done in rows)


def current_period(match):
    clock = MatchClock.objects.filter(match=match).first()
    return clock.current_period if clock else 1


def set_summary(match):
    """Set-by-set state of a FULL_LIVE set-based match, from its non-voided events."""
    by_period = {}
    for e in match.events.filter(is_voided=False, period__isnull=False).select_related("event_type"):
        et = e.event_type
        if et.points <= 0 or et.is_shootout:
            continue
        credited = other_team_id(match, e.team_id) if et.credits_opponent else e.team_id
        h, a = by_period.get(e.period, (0, 0))
        by_period[e.period] = (h + et.points, a) if credited == match.home_team_id else (h, a + et.points)
    return sets.summarize(match, by_period)


def recalculate_score(match):
    """Score = sum of points of non-voided events credited to each team (v2.0 section 6).

    Set-based sports: score = sets won, each set's points go to PeriodScore and
    the clock row's current_period follows the set being played.
    Only FULL_LIVE matches derive their score from events. Caller must hold the lock.
    """
    if match.sport.uses_sets:
        summary = set_summary(match)
        match.home_score, match.away_score = summary.home_sets, summary.away_sets
        save_period_scores(match, [(r.period, r.home, r.away, r.is_complete) for r in summary.rows])
        period = summary.current_period or (summary.rows[-1].period if summary.rows else 1)
        MatchClock.objects.filter(match=match).update(current_period=period)
        match.save(update_fields=["home_score", "away_score", "updated_at"])
        return
    home = away = home_so = away_so = 0
    has_shootout = False
    by_period = {}
    for e in match.events.filter(is_voided=False).select_related("event_type"):
        et = e.event_type
        if et.is_shootout:
            has_shootout = True
        if et.points <= 0:
            continue
        credited = other_team_id(match, e.team_id) if et.credits_opponent else e.team_id
        is_home = credited == match.home_team_id
        if et.is_shootout:
            home_so, away_so = (home_so + et.points, away_so) if is_home else (home_so, away_so + et.points)
        else:
            home, away = (home + et.points, away) if is_home else (home, away + et.points)
            h, a = by_period.get(e.period, (0, 0))
            by_period[e.period] = (h + et.points, a) if is_home else (h, a + et.points)
    match.home_score, match.away_score = home, away
    now_period = current_period(match)
    finished = match.status == Status.FINISHED
    last = max([now_period, *by_period]) if by_period else now_period
    save_period_scores(match, [(p, *by_period.get(p, (0, 0)), finished or p < now_period)
                               for p in range(1, last + 1)])
    if has_shootout:
        match.home_shootout_score, match.away_shootout_score = home_so, away_so
    else:
        match.home_shootout_score = match.away_shootout_score = None
    match.save(update_fields=["home_score", "away_score", "home_shootout_score",
                              "away_shootout_score", "updated_at"])


def require_sets_decided(match):
    """A set-based match can only finish once a team has won enough sets."""
    if match.sport.uses_sets and max(match.home_score, match.away_score) < match.sets_to_win:
        raise ValidationError(
            f"Neither team has won {match.sets_to_win} sets yet "
            f"({match.home_score}-{match.away_score}).")


def _typed_periods(match, data):
    """Work out score and PeriodScore rows from the score form.

    Returns (home_score, away_score, rows). Set-based sports: the score is the
    sets won, checked against each set's points when those are given.
    """
    periods = data.get("period_scores")
    home, away = data.get("home_score"), data.get("away_score")
    if periods is None and (home is None or away is None):
        raise ValidationError("Give home_score and away_score, or period_scores.")
    finishing = data.get("finish") or match.status == Status.FINISHED
    if match.sport.uses_sets:
        if periods is None:
            need = match.sets_to_win
            if home > need or away > need or (home == need and away == need):
                raise ValidationError(f"A best of {match.period_count} ends when a team wins {need} sets.")
            return home, away, None
        if len(periods) > match.period_count:
            raise ValidationError({"period_scores": f"At most {match.period_count} sets."})
        summary = sets.summarize(match, {i: (p["home"], p["away"]) for i, p in enumerate(periods, 1)})
        if summary.ignored_periods or len(summary.rows) < len(periods):
            bad = (summary.ignored_periods or [len(summary.rows) + 1])[0]
            raise ValidationError({"period_scores": (
                f"Set {bad} can't have points: an earlier set isn't won yet "
                f"(to {match.set_points_target}, by {match.set_win_margin or 1}) or the match is already decided.")})
        if finishing and summary.current_period is not None and len(periods) >= summary.current_period:
            row = summary.rows[-1]
            if row.home or row.away:
                raise ValidationError({"period_scores": f"Set {row.period} isn't finished."})
        hs, aws = summary.home_sets, summary.away_sets
        if home is not None and (home, away) != (hs, aws):
            raise ValidationError({"home_score": f"The set scores give {hs}-{aws}, not {home}-{away}."})
        rows = [(r.period, r.home, r.away, r.is_complete) for r in summary.rows if r.home or r.away]
        return hs, aws, rows
    if periods is None:
        return home, away, None
    hs, aws = sum(p["home"] for p in periods), sum(p["away"] for p in periods)
    if home is not None and (home, away) != (hs, aws):
        raise ValidationError({"home_score": f"The period scores add up to {hs}-{aws}, not {home}-{away}."})
    last = len(periods)
    rows = [(i, p["home"], p["away"], finishing or i < last) for i, p in enumerate(periods, 1)]
    return hs, aws, rows


def set_score(user, match_id, data):
    """Manual score entry for SCORE_ONLY / RESULTS_ONLY matches."""
    with transaction.atomic():
        match = lock_match(match_id)
        if match.coverage_tier == CoverageTier.FULL_LIVE:
            raise ValidationError("FULL_LIVE scores come from match events; log or void an event instead.")
        if match.coverage_tier == CoverageTier.RESULTS_ONLY:
            require_admin(user, match)
        else:
            require_reporter(user, match)
            if match.status not in (Status.LIVE, Status.FINISHED) and not data.get("finish"):
                raise ValidationError("Start the match before entering a score.")
        hs, aws = data.get("home_shootout_score"), data.get("away_shootout_score")
        if (hs is None) != (aws is None):
            raise ValidationError("Give both shootout scores or neither.")
        if hs is not None and not match.shootout_enabled:
            raise ValidationError("Shootouts are not enabled for this match.")
        before = snapshot(match)
        winner_before = tie_winner(match)
        match.home_score, match.away_score, rows = _typed_periods(match, data)
        match.home_shootout_score, match.away_shootout_score = hs, aws
        if data.get("finish") and match.status != Status.FINISHED:
            if match.status not in (Status.SCHEDULED, Status.LIVE):
                raise ValidationError(f"A {match.status} match can't be finished.")
            now = timezone.now()
            match.started_at = match.started_at or now
            match.finished_at = now
            match.status = Status.FINISHED
        if match.status == Status.FINISHED:
            require_sets_decided(match)
        match.save()
        if rows is not None:
            save_period_scores(match, rows)
        log_action(user, AuditLog.Action.UPDATE, match, before,
                   {**snapshot(match), **({"period_scores": [list(r[:3]) for r in rows]} if rows else {})})
        sync_knockout_tie(user, match, winner_before)
    return match


# ---------------------------------------------------------------- status

TRANSITIONS = {
    Status.SCHEDULED: {Status.LIVE, Status.POSTPONED, Status.CANCELLED},
    Status.POSTPONED: {Status.SCHEDULED, Status.CANCELLED},
    # Abandoned (weather, injury...): POSTPONED keeps the events, score and clock, so the match
    # carries on from there once it's rescheduled; CANCELLED ends it with no result.
    Status.LIVE: {Status.FINISHED, Status.POSTPONED, Status.CANCELLED},
    Status.FINISHED: set(),
    Status.CANCELLED: set(),
}


def change_status(user, match_id, new_status, scheduled_at=None):
    with transaction.atomic():
        match = lock_match(match_id)
        if new_status not in TRANSITIONS[match.status]:
            raise ValidationError(f"A match can't go from {match.status} to {new_status}.")
        if new_status in (Status.LIVE, Status.FINISHED):
            require_reporter(user, match)
            if match.coverage_tier == CoverageTier.RESULTS_ONLY:
                raise ValidationError("RESULTS_ONLY matches are finished by entering the final score.")
        else:
            require_admin(user, match)

        before = snapshot(match)
        now = timezone.now()
        if new_status == Status.LIVE:
            match.started_at = match.started_at or now  # keep it when an abandoned match resumes
            if match.coverage_tier == CoverageTier.FULL_LIVE:
                MatchClock.objects.get_or_create(match=match, defaults={"updated_by": user})
        elif new_status == Status.FINISHED:
            require_sets_decided(match)
            match.finished_at = now
        elif new_status == Status.SCHEDULED and scheduled_at:
            match.scheduled_at = scheduled_at
        if match.status == Status.LIVE:
            clock = MatchClock.objects.select_for_update().filter(match=match).first()
            if clock and clock.is_running:
                _pause(clock, user, now)
        match.status = new_status
        match.save()
        if new_status == Status.FINISHED and match.coverage_tier == CoverageTier.FULL_LIVE \
                and not match.sport.uses_sets:
            recalculate_score(match)  # mark every period complete
        log_action(user, AuditLog.Action.UPDATE, match, before, snapshot(match))
        sync_knockout_tie(user, match, None)
    return match


def tie_winner(match):
    """Id of the team that wins this match's knockout tie, or None while it isn't decided."""
    tie = match.knockout_tie
    if tie is None or tie.home_team_id is None or tie.away_team_id is None:
        return None
    legs = list(tie.matches.exclude(status=Status.CANCELLED))
    if not legs or any(m.status != Status.FINISHED for m in legs):
        return None
    if not match.stage.two_legged:
        return legs[0].winner_id  # higher score, then shootout
    if len(legs) < 2:
        return None
    totals = {tie.home_team_id: 0, tie.away_team_id: 0}
    for m in legs:
        totals[m.home_team_id] = totals.get(m.home_team_id, 0) + m.home_score
        totals[m.away_team_id] = totals.get(m.away_team_id, 0) + m.away_score
    if totals[tie.home_team_id] != totals[tie.away_team_id]:
        return max(totals, key=totals.get)
    # Level on aggregate: the second leg's shootout decides (v3.0 12.2).
    leg2 = max(legs, key=lambda m: (m.leg_number or 0, m.scheduled_at))
    hs, aws = leg2.home_shootout_score, leg2.away_shootout_score
    if hs is None or hs == aws:
        return None
    return leg2.home_team_id if hs > aws else leg2.away_team_id


def sync_knockout_tie(user, match, winner_before):
    """After a match finishes or its result is corrected, bring the bracket in line (v3.0 12.2).

    Records the tie's winner and puts them in the next round. When a correction changes the
    winner, the next round follows, including fixtures already scheduled with the wrong team.
    A next round that has already kicked off is left alone. Nothing happens when the result
    didn't change, so a winner an Admin set by hand (a walkover) is kept.
    Caller must hold the match lock.
    """
    if match.knockout_tie_id is None:
        return
    # Lock the tie before reading its legs: two legs can finish at the same moment.
    tie = KnockoutTie.objects.select_for_update().get(pk=match.knockout_tie_id)
    winner = tie_winner(match)
    if winner == winner_before:
        return
    tie.winner_team_id = winner
    tie.save(update_fields=["winner_team"])
    if tie.advances_to_tie_id is None:
        return
    fixtures = list(Match.objects.select_for_update(of=("self",))
                    .filter(knockout_tie_id=tie.advances_to_tie_id).order_by("pk"))
    if any(m.started_at or m.status in (Status.LIVE, Status.FINISHED) for m in fixtures):
        return
    slot = "home_team" if tie.advances_to_slot == "HOME" else "away_team"
    # Only this side: the other semi-final may be filling the other one right now.
    KnockoutTie.objects.filter(pk=tie.advances_to_tie_id).update(**{f"{slot}_id": winner})
    if winner is None:
        return
    loser = tie.away_team_id if winner == tie.home_team_id else tie.home_team_id
    for fixture in fixtures:
        if fixture.status == Status.CANCELLED or loser not in (fixture.home_team_id, fixture.away_team_id):
            continue
        before = snapshot(fixture)
        side = "home_team_id" if fixture.home_team_id == loser else "away_team_id"
        setattr(fixture, side, winner)
        fixture.save(update_fields=[side.removesuffix("_id"), "updated_at"])
        fixture.lineup_entries.filter(team_id=loser).delete()
        log_action(user, AuditLog.Action.UPDATE, fixture, before, snapshot(fixture))


# ---------------------------------------------------------------- match format

FORMAT_FIELDS = ("period_count", "period_length_seconds", "set_points_target",
                 "deciding_set_points_target", "set_win_margin")


def change_format(user, match_id, data):
    """Change how long the match is (sets to play, set targets, period length) before it starts.

    The competition decides the default; the Admin or an assigned Reporter can adjust it
    for one match until it goes live (e.g. a best of 3 instead of 5 because of time).
    """
    from sports.rules import effective, set_rule_errors

    with transaction.atomic():
        match = lock_match(match_id)
        if not (is_admin_of(user, match.sport_id) or can_report_match(user, match)):
            raise PermissionDenied("Only the sport's Admin or an assigned Reporter can do that.")
        if match.status not in (Status.SCHEDULED, Status.POSTPONED) or match.started_at:
            raise ValidationError("The format can only be changed before the match starts.")
        errors = set_rule_errors(match.sport.uses_sets, effective(data, match), match.sport.name)
        if errors:
            raise ValidationError(errors)
        before = snapshot(match)
        for field, value in data.items():
            setattr(match, field, value)
        match.save()
        log_action(user, AuditLog.Action.UPDATE, match, before, snapshot(match))
    return match


# ---------------------------------------------------------------- clock

def _lock_clock(user, match_id):
    match = lock_match(match_id)
    require_reporter(user, match)
    if match.coverage_tier != CoverageTier.FULL_LIVE:
        raise ValidationError("Only FULL_LIVE matches have a clock.")
    if match.status != Status.LIVE:
        raise ValidationError("The clock only runs while the match is LIVE.")
    clock = MatchClock.objects.select_for_update().get(match=match)
    return match, clock


CLOCKLESS_ACTIONS = {"next_period"}


def _pause(clock, user, now):
    clock.accumulated_seconds = clock.elapsed_seconds(now)
    clock.is_running = False
    clock.last_started_at = None
    clock.updated_by = user
    clock.save()


def clock_action(user, match_id, action, seconds=None):
    with transaction.atomic():
        match, clock = _lock_clock(user, match_id)
        if not match.sport.has_clock:
            if match.sport.uses_sets:
                raise ValidationError(f"{match.sport.name} has no clock: a new set starts by itself "
                                      "when the previous one is won.")
            if action not in CLOCKLESS_ACTIONS:
                raise ValidationError(f"{match.sport.name} has no clock; only next_period is allowed.")
        now = timezone.now()
        before = snapshot(clock)
        if action == "start":
            if clock.is_running:
                raise ValidationError("The clock is already running.")
            clock.is_running = True
            clock.last_started_at = now
        elif action == "pause":
            if not clock.is_running:
                raise ValidationError("The clock is not running.")
            _pause(clock, user, now)
        elif action == "set":
            # Manual correction of elapsed time in the current period.
            if seconds is None or seconds < 0:
                raise ValidationError({"seconds": "A non-negative number of seconds is required."})
            clock.accumulated_seconds = seconds
            if clock.is_running:
                clock.last_started_at = now
        elif action == "added_time":
            if not match.has_stoppage_time:
                raise ValidationError("This match has no stoppage time.")
            if seconds is None or seconds < 0:
                raise ValidationError({"seconds": "A non-negative number of seconds is required."})
            clock.added_time_seconds = seconds
        elif action == "next_period":
            limit = max_period(match)
            if limit is not None and clock.current_period >= limit:
                raise ValidationError("No more periods are allowed for this match.")
            clock.current_period += 1
            clock.accumulated_seconds = 0
            clock.added_time_seconds = 0
            clock.is_running = False
            clock.last_started_at = None
        else:
            raise ValidationError(f"Unknown clock action '{action}'.")
        clock.updated_by = user
        clock.save()
        log_action(user, AuditLog.Action.UPDATE, clock, before, snapshot(clock))
    return match, clock


# ---------------------------------------------------------------- lineups

def set_lineup(user, match_id, team, entries):
    """Replace one team's lineup for a match."""
    with transaction.atomic():
        match = lock_match(match_id)
        require_reporter(user, match)
        if match.coverage_tier == CoverageTier.RESULTS_ONLY:
            raise ValidationError("RESULTS_ONLY matches have no lineups.")
        if team.id not in (match.home_team_id, match.away_team_id):
            raise ValidationError({"team": "Team is not playing in this match."})
        if match.status in (Status.CANCELLED, Status.POSTPONED):
            raise ValidationError(f"Can't set a lineup for a {match.status} match.")

        day = match.scheduled_at.date()
        starters = sum(1 for e in entries if e["is_starter"])
        if starters != match.sport.starters_count:
            raise ValidationError(
                {"entries": f"{match.sport.name} needs exactly {match.sport.starters_count} starters "
                            f"(got {starters})."})
        players = [e["player"].id for e in entries]
        if len(set(players)) != len(players):
            raise ValidationError({"entries": "A player is listed twice."})

        rows = []
        for e in entries:
            stint = stint_for(e["player"], team, day)
            if stint is None:
                raise ValidationError(
                    {"entries": f"{e['player']} isn't in {team.name}'s squad on {day}."})
            position = e.get("position") or stint.position
            if position.sport_id != match.sport_id:
                raise ValidationError({"entries": "Position belongs to another sport."})
            jersey = e.get("jersey_number", stint.jersey_number)
            rows.append(LineupEntry(match=match, team=team, player=e["player"], position=position,
                                    jersey_number=jersey, is_starter=e["is_starter"]))

        old = list(match.lineup_entries.filter(team=team).values("player_id", "is_starter"))
        match.lineup_entries.filter(team=team).delete()
        LineupEntry.objects.bulk_create(rows)
        log_action(user, AuditLog.Action.UPDATE, match,
                   before={"lineup": {"team": team.id, "entries": old}},
                   after={"lineup": {"team": team.id,
                                     "entries": [{"player_id": r.player_id, "is_starter": r.is_starter}
                                                 for r in rows]}})
    return match


# ---------------------------------------------------------------- reporter panel

# ---------------------------------------------------------------- sendings-off

# Sports where a player can be put out of a match.
#   football:   a red card, or a second yellow, sends the player off. They aren't replaced.
#   basketball: a fifth foul fouls the player out. They stay on court until substituted.
# (A volleyball red card is a penalty point, not a sending-off, so it isn't listed.)
REMOVAL_RULES = {
    "football": {"codes": ("YELLOW_CARD", "RED_CARD"), "replaced": False},
    "basketball": {"codes": ("FOUL",), "replaced": True},
}
FOULS_TO_FOUL_OUT = 5


def sent_off_players(match):
    """Players put out of the match so far (sent off or fouled out), as {player_id: team_id}.

    Voided events don't count.
    """
    rule = REMOVAL_RULES.get(match.sport.slug)
    if rule is None:
        return {}
    counts, out = {}, {}  # counts are per (player, event code)
    events = (match.events.filter(is_voided=False, player__isnull=False,
                                  event_type__code__in=rule["codes"])
              .values_list("player_id", "team_id", "event_type__code"))
    for pid, team_id, code in events:
        n = counts[pid, code] = counts.get((pid, code), 0) + 1
        if (code == "RED_CARD" or (code == "YELLOW_CARD" and n >= 2)
                or (code == "FOUL" and n >= FOULS_TO_FOUL_OUT)):
            out[pid] = team_id
    return out


def _action_group(et):
    if et.is_shootout:
        return "shootout"
    if et.points > 0 and et.credits_opponent:
        return "errors"
    if et.points > 0:
        return "scoring"
    if et.related_player_role == "PLAYER_IN":
        return "substitutions"
    if et.code in ATTEMPT_CODES:
        return "attempts"
    if et.code in DISCIPLINE_CODES:
        return "discipline"
    return "other"


# Console groups for actions that score nothing.
ATTEMPT_CODES = {"SHOT_ON_TARGET", "SHOT_OFF_TARGET", "FT_MISSED", "MISS_2", "MISS_3"}
DISCIPLINE_CODES = {"YELLOW_CARD", "RED_CARD", "FOUL", "OFFSIDE", "TURNOVER"}


def control_panel(user, match):
    """What the reporter's screen needs: the action buttons, then a grid of each team's players.

    The flow is: tap an action, tap the team's player who did it (and the assisting or
    incoming player when the action has one). on_court follows substitutions logged so far.
    """
    require_reporter(user, match)
    entries = list(match.lineup_entries.select_related("player", "position"))
    subs = (match.events.filter(is_voided=False, event_type__related_player_role="PLAYER_IN")
            .order_by("period", "clock_seconds", "id"))

    def chip(e):
        return {"id": e.player.id, "first_name": e.player.first_name, "last_name": e.player.last_name,
                "photo": e.player.photo, "jersey_number": e.jersey_number,
                "position": e.position.code if e.position else None}

    sent_off = sent_off_players(match)
    replaced = REMOVAL_RULES.get(match.sport.slug, {}).get("replaced", False)
    teams = {}
    for side, team in (("home", match.home_team), ("away", match.away_team)):
        rows = {e.player_id: e for e in entries if e.team_id == team.id}
        court = [pid for pid, e in rows.items() if e.is_starter]
        for s in subs:
            if s.team_id != team.id:
                continue
            if s.player_id in court:
                court.remove(s.player_id)
            if s.related_player_id in rows and s.related_player_id not in court:
                court.append(s.related_player_id)
        if not replaced:
            court = [pid for pid in court if pid not in sent_off]
        teams[side] = {
            "team": {"id": team.id, "name": team.name, "short_name": team.short_name, "logo": team.logo},
            "on_court": [chip(rows[pid]) for pid in court],
            "bench": [chip(e) for pid, e in rows.items() if pid not in court and pid not in sent_off],
            "has_lineup": bool(rows),
            "sent_off": sorted(pid for pid, tid in sent_off.items() if tid == team.id),
        }
    actions = [{"id": et.id, "code": et.code, "name": et.name, "points": et.points,
                "credits_opponent": et.credits_opponent, "player_required": et.player_required,
                "related_player_role": et.related_player_role, "group": _action_group(et)}
               for et in match.sport.event_types.filter(is_active=True)
               if match.shootout_enabled or not et.is_shootout]
    clock = MatchClock.objects.filter(match=match).first()
    return {
        "match": match.id, "status": match.status, "coverage_tier": match.coverage_tier,
        "score": {"home": match.home_score, "away": match.away_score,
                  "unit": "sets" if match.sport.uses_sets else "points",
                  "periods": [{"period": p.period, "home": p.home_points, "away": p.away_points,
                               "is_complete": p.is_complete} for p in match.period_scores.all()]},
        "clock": clock_state(match, clock) if clock else None,
        "actions": actions,
        "teams": teams,
    }


# ---------------------------------------------------------------- events

def create_event(user, match_id, data):
    with transaction.atomic():
        match = lock_match(match_id)
        require_reporter(user, match)
        if match.coverage_tier != CoverageTier.FULL_LIVE:
            raise ValidationError("Events are only logged for FULL_LIVE matches.")
        if match.status != Status.LIVE and not (match.status == Status.FINISHED and is_super_admin(user)):
            raise ValidationError("Events can only be logged while the match is LIVE.")

        et, team = data["event_type"], data["team"]
        player, related = data.get("player"), data.get("related_player")
        if et.sport_id != match.sport_id or not et.is_active:
            raise ValidationError({"event_type": "Not an active event type of this sport."})
        if team.id not in (match.home_team_id, match.away_team_id):
            raise ValidationError({"team": "Team is not playing in this match."})
        if et.is_shootout and not match.shootout_enabled:
            raise ValidationError({"event_type": "Shootouts are not enabled for this match."})

        if et.player_required and player is None:
            raise ValidationError({"player": f"Pick the player for '{et.name}'."})
        day = match.scheduled_at.date()
        for field, p in (("player", player), ("related_player", related)):
            if p is not None and stint_for(p, team, day) is None:
                raise ValidationError({field: f"{p} isn't in {team.name}'s squad on {day}."})
        role = et.related_player_role
        if role == "PLAYER_IN":
            if player is None or related is None:
                raise ValidationError("A substitution needs the player going off and the player coming on.")
        elif role == "NONE" and related is not None:
            raise ValidationError({"related_player": f"{et.name} has no related player."})
        if player is not None and related is not None and player.id == related.id:
            raise ValidationError({"related_player": "Must be a different player."})
        sent_off = sent_off_players(match)
        rule = REMOVAL_RULES.get(match.sport.slug, {})
        out_word = "fouled out" if match.sport.slug == "basketball" else "been sent off"
        for field, p in (("player", player), ("related_player", related)):
            if p is None or p.id not in sent_off:
                continue
            # A fouled-out basketball player may still be substituted off.
            if field == "player" and role == "PLAYER_IN" and rule.get("replaced"):
                continue
            raise ValidationError({field: f"{p} has {out_word} and can't take part any more."})

        if et.is_shootout:
            period = clock_seconds = None
        elif not match.sport.has_clock:
            if data.get("clock_seconds") is not None:
                raise ValidationError({"clock_seconds": f"{match.sport.name} has no clock."})
            clock_seconds = None
            now_period = current_period(match)
            period = data.get("period") or now_period
            if match.sport.uses_sets:
                summary = set_summary(match)
                if et.points > 0 and summary.decided:
                    raise ValidationError(
                        f"The match is decided ({summary.home_sets}-{summary.away_sets}); finish it.")
                if summary.current_period and period > summary.current_period:
                    raise ValidationError({"period": f"Set {summary.current_period} is still being played."})
            limit = max_period(match)
            if period < 1 or (limit is not None and period > limit):
                raise ValidationError({"period": "Period is outside this match's rules."})
        else:
            period, clock_seconds = data.get("period"), data.get("clock_seconds")
            if period is None or clock_seconds is None:
                clock = MatchClock.objects.filter(match=match).first()
                if clock is None:
                    raise ValidationError("Give period and clock_seconds (no live clock).")
                period = period or clock.current_period
                clock_seconds = clock.elapsed_seconds() if clock_seconds is None else clock_seconds
            limit = max_period(match)
            if period < 1 or (limit is not None and period > limit):
                raise ValidationError({"period": "Period is outside this match's rules."})

        winner_before = tie_winner(match)
        event = MatchEvent.objects.create(
            match=match, event_type=et, team=team, player=player, related_player=related,
            period=period, clock_seconds=clock_seconds, created_by=user)
        log_action(user, AuditLog.Action.CREATE, event, after=snapshot(event))
        recalculate_score(match)
        sync_knockout_tie(user, match, winner_before)
    return event


def void_event(user, match_id, event_id):
    with transaction.atomic():
        match = lock_match(match_id)
        require_reporter(user, match)
        event = get_object_or_404(MatchEvent.objects.select_for_update(), pk=event_id, match=match)
        if event.is_voided:
            raise ValidationError("Event is already voided.")
        before = snapshot(event)
        winner_before = tie_winner(match)
        event.is_voided = True
        event.voided_by = user
        event.voided_at = timezone.now()
        event.save()
        log_action(user, AuditLog.Action.VOID, event, before, snapshot(event))
        recalculate_score(match)
        sync_knockout_tie(user, match, winner_before)
    return event
