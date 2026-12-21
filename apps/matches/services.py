"""
Match write operations that touch more than one row. Each runs in a single
transaction with a row lock on the match (Data Model v2 section 8), so two
reporters logging at the same time cannot leave the score out of step.
"""

from django.db import transaction
from django.utils import timezone

from core.audit import log_action
from core.models import AuditLog

from .models import Match, MatchClock, MatchEvent


def recalculate_score(match):
    """
    Score = sum of points of non-voided events credited to each team (to the
    opposing team when the event type credits_opponent). Shootout events feed
    the shootout score the same way. Caller must hold the match row lock.
    """
    totals = {
        False: {match.home_team_id: 0, match.away_team_id: 0},  # regular play
        True: {match.home_team_id: 0, match.away_team_id: 0},  # shootout
    }
    has_shootout_events = False
    events = match.events.filter(is_voided=False).select_related("event_type")
    for event in events:
        event_type = event.event_type
        if event_type.is_shootout:
            has_shootout_events = True
        if event.team_id not in totals[False]:
            continue
        credited = event.team_id
        if event_type.credits_opponent:
            credited = match.away_team_id if event.team_id == match.home_team_id else match.home_team_id
        totals[event_type.is_shootout][credited] += event_type.points

    match.home_score = totals[False][match.home_team_id]
    match.away_score = totals[False][match.away_team_id]
    if has_shootout_events:
        match.home_shootout_score = totals[True][match.home_team_id]
        match.away_shootout_score = totals[True][match.away_team_id]
    else:
        match.home_shootout_score = None
        match.away_shootout_score = None
    match.save(
        update_fields=[
            "home_score", "away_score", "home_shootout_score", "away_shootout_score", "updated_at",
        ]
    )
    return match


@transaction.atomic
def create_event(user, **data):
    match = Match.objects.select_for_update().get(pk=data["match"].pk)
    data["match"] = match
    event = MatchEvent.objects.create(created_by=user, **data)
    recalculate_score(match)
    return event


@transaction.atomic
def void_event(user, event):
    match = Match.objects.select_for_update().get(pk=event.match_id)
    event = MatchEvent.objects.select_for_update().get(pk=event.pk)
    if event.is_voided:
        return event
    event.is_voided = True
    event.voided_by = user
    event.voided_at = timezone.now()
    event.save(update_fields=["is_voided", "voided_by", "voided_at"])
    log_action(user, AuditLog.Action.VOID, event)
    recalculate_score(match)
    return event


def status_timestamps(match, new_status):
    """
    started_at/finished_at to set when a match moves to new_status. Applied
    in the same save as the status, because a FINISHED match must have
    finished_at (DB constraint).
    """
    now = timezone.now()
    values = {}
    if new_status in (Match.Status.LIVE, Match.Status.FINISHED) and (
        match is None or match.started_at is None
    ):
        values["started_at"] = now
    if new_status == Match.Status.FINISHED and (match is None or match.finished_at is None):
        values["finished_at"] = now
    return values


def ensure_clock(user, match):
    """A clock row exists only for FULL_LIVE matches, created when they go live."""
    if match.status == Match.Status.LIVE and match.coverage_tier == Match.CoverageTier.FULL_LIVE:
        MatchClock.objects.get_or_create(match=match, defaults={"updated_by": user})


def _plain(value):
    return value.pk if hasattr(value, "pk") else value


@transaction.atomic
def update_event(user, serializer):
    """Save an edited event and recalculate the score under the match lock."""
    match = Match.objects.select_for_update().get(pk=serializer.instance.match_id)
    fields = list(serializer.validated_data)
    before = {f: _plain(getattr(serializer.instance, f)) for f in fields}
    event = serializer.save()
    after = {f: _plain(getattr(event, f)) for f in fields}
    log_action(user, AuditLog.Action.UPDATE, event, before=before, after=after)
    recalculate_score(match)
    return event


# --- Clock control (FR5) ---------------------------------------------------

def _locked_clock(clock):
    return MatchClock.objects.select_for_update().select_related("match__sport").get(pk=clock.pk)


@transaction.atomic
def start_clock(user, clock):
    clock = _locked_clock(clock)
    if not clock.is_running:
        clock.is_running = True
        clock.last_started_at = timezone.now()
        clock.updated_by = user
        clock.save()
    return clock


@transaction.atomic
def pause_clock(user, clock):
    """Fold the running time into accumulated_seconds."""
    clock = _locked_clock(clock)
    if clock.is_running:
        clock.accumulated_seconds = clock.elapsed_seconds()
        clock.is_running = False
        clock.last_started_at = None
        clock.updated_by = user
        clock.save()
    return clock


@transaction.atomic
def correct_clock(user, clock, elapsed_seconds=None, current_period=None, added_time_seconds=None):
    """Manual correction: overwrite the clock values and log the change."""
    clock = _locked_clock(clock)
    before = {
        "accumulated_seconds": clock.elapsed_seconds(),
        "current_period": clock.current_period,
        "added_time_seconds": clock.added_time_seconds,
    }
    now = timezone.now()
    if elapsed_seconds is not None:
        clock.accumulated_seconds = elapsed_seconds
        if clock.is_running:
            clock.last_started_at = now
    if current_period is not None:
        clock.current_period = current_period
    if added_time_seconds is not None:
        clock.added_time_seconds = added_time_seconds
    clock.updated_by = user
    clock.save()
    after = {
        "accumulated_seconds": clock.accumulated_seconds,
        "current_period": clock.current_period,
        "added_time_seconds": clock.added_time_seconds,
    }
    log_action(user, AuditLog.Action.UPDATE, clock, before=before, after=after)
    return clock
