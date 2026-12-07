"""Seed volleyball: best of 5 sets, no clock, FIVB 3-2-1 table points."""

from django.db import migrations

VOLLEYBALL = {
    "sport": dict(
        name="Volleyball", slug="volleyball", clock_direction="UP", period_label="Set",
        scoring_mode="SETS", has_clock=False,
        starters_count=6, points_for_win=3, points_for_draw=None,
        points_for_narrow_win=2, points_for_narrow_loss=1,
        coverage_tier="FULL_LIVE", period_count=5,
        period_length_seconds=1500,  # unused: volleyball has no clock
        has_stoppage_time=False, extra_time_enabled=False, shootout_enabled=False,
        set_points_target=25, deciding_set_points_target=15, set_win_margin=2,
    ),
    "positions": [("S", "Setter"), ("OH", "Outside hitter"), ("OPP", "Opposite"),
                  ("MB", "Middle blocker"), ("L", "Libero"), ("DS", "Defensive specialist")],
    "event_types": [
        dict(code="POINT", name="Point", points=1),
        dict(code="ATTACK_KILL", name="Attack kill", points=1),
        dict(code="ACE", name="Service ace", points=1),
        dict(code="BLOCK", name="Block point", points=1),
        dict(code="ERROR", name="Error (point to opponent)", points=1, credits_opponent=True),
        dict(code="YELLOW_CARD", name="Yellow card"),
        dict(code="RED_CARD", name="Red card (point to opponent)", points=1,
             credits_opponent=True),
        dict(code="SUBSTITUTION", name="Substitution", related_player_role="PLAYER_IN"),
    ],
    "ranking": ["POINTS", "WINS", "SET_RATIO", "SET_POINTS_RATIO", "HEAD_TO_HEAD_POINTS"],
}


def seed(apps, schema_editor):
    Sport = apps.get_model("sports", "Sport")
    Position = apps.get_model("sports", "Position")
    EventType = apps.get_model("sports", "EventType")
    RankingRule = apps.get_model("competitions", "RankingRule")
    spec = VOLLEYBALL
    sport, _ = Sport.objects.get_or_create(slug=spec["sport"]["slug"], defaults=spec["sport"])
    for code, name in spec["positions"]:
        Position.objects.get_or_create(sport=sport, code=code, defaults={"name": name})
    for et in spec["event_types"]:
        et = dict(et)
        EventType.objects.get_or_create(sport=sport, code=et.pop("code"), defaults=et)
    for priority, criterion in enumerate(spec["ranking"], start=1):
        RankingRule.objects.get_or_create(sport=sport, priority=priority,
                                          defaults={"criterion": criterion})


class Migration(migrations.Migration):
    dependencies = [
        ("competitions", "0004_set_ratio_criteria"),
        ("sports", "0002_sets_and_clockless"),
    ]

    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
