"""Who was on the pitch, and when: minutes played, sendings-off, +/- and clean sheets.

Worked out from the lineup, substitutions and sendings-off, and the clock, so it
is never stored and can't go stale. Times are "match seconds": seconds since
kick-off counting each period at its full length (stoppage time is not counted,
so a full football match is 90 minutes). Sports with no clock count sets instead.
"""

from dataclasses import dataclass, field

from django.utils import timezone

from .models import Match, MatchClock
from .services import event_time_label, period_length, period_offset, sent_off_players


@dataclass
class Stint:
    player_id: int
    team_id: int
    started: bool
    on_at: int  # match seconds, or set number for sports with no clock
    off_at: int | None = None
    off_reason: str | None = None  # "sub", "sent_off" or None (stayed on)
    on_label: str | None = None  # "46'" when they came on
    off_label: str | None = None
    intervals: list = field(default_factory=list)  # [(start, end)] once end is known


def _abs(match, period, clock_seconds):
    """Match seconds of an event, with stoppage time folded into the end of its period."""
    if period is None or clock_seconds is None:
        return None
    return period_offset(match, period) + min(clock_seconds, period_length(match, period))


def match_now(match, events=None):
    """How far the match has got: match seconds (or the set number) now, or at full time."""
    if match.status not in (Match.Status.LIVE, Match.Status.FINISHED):
        return None
    clock = MatchClock.objects.filter(match=match).first()
    if not match.sport.has_clock:
        if match.status == Match.Status.FINISHED and match.sport.uses_sets:
            return max(1, (match.home_score or 0) + (match.away_score or 0))
        return clock.current_period if clock else 1
    events = events if events is not None else match.events.filter(is_voided=False)
    last_period = max([e.period for e in events if e.period] + [clock.current_period if clock else 1])
    if match.status == Match.Status.FINISHED:
        last_period = max(last_period, match.period_count)
        return period_offset(match, last_period) + period_length(match, last_period)
    elapsed = clock.elapsed_seconds(timezone.now()) if clock else 0
    period = clock.current_period if clock else last_period
    return period_offset(match, period) + min(elapsed, period_length(match, period))


def stints(match, events=None):
    """{player_id: Stint} for everyone who took part, from the lineup and the events.

    Players with events but no lineup entry (the reporter skipped lineups) are left out:
    without a lineup there is no way to know when they were on.
    """
    if events is None:
        events = list(match.events.filter(is_voided=False).select_related("event_type"))
    else:
        events = [e for e in events if not e.is_voided]
    clockless = not match.sport.has_clock
    out = {}
    for le in match.lineup_entries.all():
        if le.is_starter:
            out[le.player_id] = Stint(le.player_id, le.team_id, True, 1 if clockless else 0)

    def when(e):
        return e.period if clockless else _abs(match, e.period, e.clock_seconds)

    order = sorted((e for e in events if e.period is not None),
                   key=lambda e: (e.period, e.clock_seconds or 0, e.id))
    for e in order:
        if e.event_type.related_player_role != "PLAYER_IN":
            continue
        t = when(e)
        off = out.get(e.player_id)
        if off is not None and off.off_at is None:
            off.off_at, off.off_reason = t, "sub"
            off.off_label = event_time_label(match, e.period, e.clock_seconds)
        if e.related_player_id and e.related_player_id not in out:
            out[e.related_player_id] = Stint(
                e.related_player_id, e.team_id, False, t,
                on_label=event_time_label(match, e.period, e.clock_seconds))

    # Football sendings-off end a player's match there and then (basketball fouls-out
    # stay on until substituted, which the loop above already handles).
    if match.sport.slug == "football":
        sent = sent_off_players(match)
        cards = [e for e in order if e.player_id in sent
                 and e.event_type.code in ("YELLOW_CARD", "RED_CARD")]
        for pid in sent:
            s = out.get(pid)
            last = [e for e in cards if e.player_id == pid]
            if s is not None and s.off_at is None and last:
                e = last[-1]
                s.off_at, s.off_reason = when(e), "sent_off"
                s.off_label = event_time_label(match, e.period, e.clock_seconds)
    return out


def minutes(match, events=None):
    """{player_id: {"seconds" or "sets", "started", "off_reason", labels}} for this match."""
    now = match_now(match, events)
    rows = {}
    for pid, s in stints(match, events).items():
        row = {"started": s.started, "subbed_on": s.on_label, "subbed_off": None,
               "sent_off": s.off_reason == "sent_off", "seconds": None, "sets": None}
        if s.off_reason == "sub":
            row["subbed_off"] = s.off_label
        if s.off_reason == "sent_off":
            row["sent_off_at"] = s.off_label
        if now is not None:
            end = s.off_at if s.off_at is not None else now
            if match.sport.has_clock:
                row["seconds"] = max(0, min(end, now) - s.on_at)
            else:
                # A set counts if they were on court for any of it.
                row["sets"] = max(0, min(end, now) - s.on_at + 1)
        rows[pid] = row
    return rows


def plus_minus(match, events=None):
    """Basketball +/-: the team's points minus the opponent's while the player was on court."""
    if events is None:
        events = list(match.events.filter(is_voided=False).select_related("event_type"))
    now = match_now(match, events)
    if now is None or not match.sport.has_clock:
        return {}
    spans = {pid: (s.on_at, s.off_at if s.off_at is not None else now, s.team_id)
             for pid, s in stints(match, events).items()}
    out = dict.fromkeys(spans, 0)
    for e in events:
        et = e.event_type
        if e.is_voided or et.points <= 0 or et.is_shootout or e.period is None:
            continue
        t = _abs(match, e.period, e.clock_seconds)
        scorer = (match.away_team_id if e.team_id == match.home_team_id else match.home_team_id) \
            if et.credits_opponent else e.team_id
        for pid, (start, end, team_id) in spans.items():
            # Points scored at the very moment of a substitution go to whoever was on before it.
            if start < t <= end or (start == 0 and t == 0):
                out[pid] += et.points if team_id == scorer else -et.points
    return out


def conceded_while_on(match, events=None):
    """{player_id: goals their team conceded while they were on} for FINISHED football matches."""
    if events is None:
        events = list(match.events.filter(is_voided=False).select_related("event_type"))
    now = match_now(match, events)
    if now is None:
        return {}
    against = []
    for e in events:
        et = e.event_type
        if e.is_voided or et.points <= 0 or et.is_shootout or e.period is None:
            continue
        scorer = (match.away_team_id if e.team_id == match.home_team_id else match.home_team_id) \
            if et.credits_opponent else e.team_id
        against.append((_abs(match, e.period, e.clock_seconds), scorer))
    out = {}
    for pid, s in stints(match, events).items():
        end = s.off_at if s.off_at is not None else now
        out[pid] = sum(1 for t, scorer in against
                       if scorer != s.team_id and s.on_at <= t <= end)
    return out
