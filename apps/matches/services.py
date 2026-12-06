"""Match business rules (Data Model v2.0 sections 4.13-4.17 and 8).

Every write that touches the score or clock runs inside a transaction holding
row locks on the match (and clock), so two reporters can't race each other.
"""

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from core.audit import log_action, snapshot
from core.models import AuditLog
from core.permissions import can_report_match, is_admin_of, is_super_admin
from sports.models import CoverageTier
from teams.models import SquadMembership

from .models import LineupEntry, Match, MatchClock, MatchEvent

Status = Match.Status


# ---------------------------------------------------------------- helpers

def ordinal(n):
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def period_label(match, period):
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
    elapsed = clock.elapsed_seconds(now)
    period = clock.current_period
    length = period_length(match, period)
    direction = match.sport.clock_direction
    return {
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
    return Match.objects.select_for_update().select_related("sport").get(pk=match_id)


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

def recalculate_score(match):
    """Score = sum of points of non-voided events credited to each team (v2.0 section 6).

    Only FULL_LIVE matches derive their score from events. Caller must hold the lock.
    """
    home = away = home_so = away_so = 0
    has_shootout = False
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
    match.home_score, match.away_score = home, away
    if has_shootout:
        match.home_shootout_score, match.away_shootout_score = home_so, away_so
    else:
        match.home_shootout_score = match.away_shootout_score = None
    match.save(update_fields=["home_score", "away_score", "home_shootout_score",
                              "away_shootout_score", "updated_at"])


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
        match.home_score, match.away_score = data["home_score"], data["away_score"]
        match.home_shootout_score, match.away_shootout_score = hs, aws
        if data.get("finish") and match.status != Status.FINISHED:
            if match.status not in (Status.SCHEDULED, Status.LIVE):
                raise ValidationError(f"A {match.status} match can't be finished.")
            now = timezone.now()
            match.started_at = match.started_at or now
            match.finished_at = now
            match.status = Status.FINISHED
        match.save()
        log_action(user, AuditLog.Action.UPDATE, match, before, snapshot(match))
        if match.status == Status.FINISHED:
            update_knockout_tie(match)
    return match


# ---------------------------------------------------------------- status

TRANSITIONS = {
    Status.SCHEDULED: {Status.LIVE, Status.POSTPONED, Status.CANCELLED},
    Status.POSTPONED: {Status.SCHEDULED, Status.CANCELLED},
    Status.LIVE: {Status.FINISHED},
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
            match.started_at = now
            if match.coverage_tier == CoverageTier.FULL_LIVE:
                MatchClock.objects.get_or_create(match=match, defaults={"updated_by": user})
        elif new_status == Status.FINISHED:
            match.finished_at = now
            clock = MatchClock.objects.select_for_update().filter(match=match).first()
            if clock and clock.is_running:
                _pause(clock, user, now)
        elif new_status == Status.SCHEDULED and scheduled_at:
            match.scheduled_at = scheduled_at
        match.status = new_status
        match.save()
        log_action(user, AuditLog.Action.UPDATE, match, before, snapshot(match))
        if new_status == Status.FINISHED:
            update_knockout_tie(match)
    return match


def update_knockout_tie(match):
    """Set a tie's winner once it's decided and push them into the next round (v3.0 12.2)."""
    tie = match.knockout_tie
    if tie is None or tie.home_team_id is None or tie.away_team_id is None:
        return
    legs = list(tie.matches.all())
    if any(m.status != Status.FINISHED for m in legs):
        return
    if match.stage.two_legged and len(legs) < 2:
        return
    totals = {tie.home_team_id: 0, tie.away_team_id: 0}
    for m in legs:
        totals[m.home_team_id] = totals.get(m.home_team_id, 0) + m.home_score
        totals[m.away_team_id] = totals.get(m.away_team_id, 0) + m.away_score
    if not match.stage.two_legged:
        winner = legs[0].winner_id  # higher score, then shootout
    elif totals[tie.home_team_id] != totals[tie.away_team_id]:
        winner = max(totals, key=totals.get)
    else:
        # Level on aggregate: the second leg's shootout decides (v3.0 12.2).
        leg2 = max(legs, key=lambda m: (m.leg_number or 0, m.scheduled_at))
        hs, aws = leg2.home_shootout_score, leg2.away_shootout_score
        winner = None
        if hs is not None and hs != aws:
            winner = leg2.home_team_id if hs > aws else leg2.away_team_id
    if winner is None:
        return
    tie.winner_team_id = winner
    tie.save(update_fields=["winner_team"])
    nxt = tie.advances_to_tie
    if nxt:
        setattr(nxt, "home_team_id" if tie.advances_to_slot == "HOME" else "away_team_id", winner)
        nxt.save()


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


def _pause(clock, user, now):
    clock.accumulated_seconds = clock.elapsed_seconds(now)
    clock.is_running = False
    clock.last_started_at = None
    clock.updated_by = user
    clock.save()


def clock_action(user, match_id, action, seconds=None):
    with transaction.atomic():
        match, clock = _lock_clock(user, match_id)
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

        if et.is_shootout:
            period = clock_seconds = None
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

        event = MatchEvent.objects.create(
            match=match, event_type=et, team=team, player=player, related_player=related,
            period=period, clock_seconds=clock_seconds, created_by=user)
        log_action(user, AuditLog.Action.CREATE, event, after=snapshot(event))
        recalculate_score(match)
    return event


def void_event(user, match_id, event_id):
    with transaction.atomic():
        match = lock_match(match_id)
        require_reporter(user, match)
        event = MatchEvent.objects.select_for_update().get(pk=event_id, match=match)
        if event.is_voided:
            raise ValidationError("Event is already voided.")
        before = snapshot(event)
        event.is_voided = True
        event.voided_by = user
        event.voided_at = timezone.now()
        event.save()
        log_action(user, AuditLog.Action.VOID, event, before, snapshot(event))
        recalculate_score(match)
    return event
