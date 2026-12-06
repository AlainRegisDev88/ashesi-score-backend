"""Seed football and basketball (Data Model v2.0, 4.2 / 4.3 / 4.4 / 4.7)."""

from django.db import migrations

SPORTS = [
    {
        "sport": dict(
            name="Football", slug="football", clock_direction="UP", period_label="Half",
            starters_count=11, points_for_win=3, points_for_draw=1,
            coverage_tier="FULL_LIVE", period_count=2, period_length_seconds=2700,
            has_stoppage_time=True, extra_time_enabled=False,
            extra_time_period_length_seconds=900, extra_time_max_periods=2,
            shootout_enabled=False,
        ),
        "positions": [("GK", "Goalkeeper"), ("DF", "Defender"), ("MF", "Midfielder"),
                      ("FW", "Forward")],
        "event_types": [
            dict(code="GOAL", name="Goal", points=1, related_player_role="ASSIST"),
            dict(code="OWN_GOAL", name="Own goal", points=1, credits_opponent=True),
            dict(code="YELLOW_CARD", name="Yellow card"),
            dict(code="RED_CARD", name="Red card"),
            dict(code="SUBSTITUTION", name="Substitution", related_player_role="PLAYER_IN"),
            dict(code="SHOOTOUT_SCORED", name="Shootout kick scored", points=1, is_shootout=True),
            dict(code="SHOOTOUT_MISSED", name="Shootout kick missed", is_shootout=True),
        ],
        "ranking": ["POINTS", "SCORE_DIFFERENCE", "SCORE_FOR", "HEAD_TO_HEAD_POINTS"],
    },
    {
        "sport": dict(
            name="Basketball", slug="basketball", clock_direction="DOWN", period_label="Quarter",
            starters_count=5, points_for_win=2, points_for_draw=None,
            coverage_tier="FULL_LIVE", period_count=4, period_length_seconds=600,
            has_stoppage_time=False, extra_time_enabled=True,
            extra_time_period_length_seconds=300, extra_time_max_periods=None,
            shootout_enabled=False,
        ),
        "positions": [("PG", "Point guard"), ("SG", "Shooting guard"), ("SF", "Small forward"),
                      ("PF", "Power forward"), ("C", "Center")],
        "event_types": [
            dict(code="POINTS_1", name="Free throw", points=1),
            dict(code="POINTS_2", name="2-pointer", points=2),
            dict(code="POINTS_3", name="3-pointer", points=3),
            dict(code="FOUL", name="Foul"),
            dict(code="SUBSTITUTION", name="Substitution", related_player_role="PLAYER_IN"),
        ],
        "ranking": ["POINTS", "HEAD_TO_HEAD_POINTS", "SCORE_DIFFERENCE", "SCORE_FOR"],
    },
]


def seed(apps, schema_editor):
    Sport = apps.get_model("sports", "Sport")
    Position = apps.get_model("sports", "Position")
    EventType = apps.get_model("sports", "EventType")
    RankingRule = apps.get_model("competitions", "RankingRule")
    for spec in SPORTS:
        sport, _ = Sport.objects.get_or_create(slug=spec["sport"]["slug"], defaults=spec["sport"])
        for code, name in spec["positions"]:
            Position.objects.get_or_create(sport=sport, code=code, defaults={"name": name})
        for et in spec["event_types"]:
            et = dict(et)
            EventType.objects.get_or_create(sport=sport, code=et.pop("code"), defaults=et)
        for priority, criterion in enumerate(spec["ranking"], start=1):
            RankingRule.objects.get_or_create(
                sport=sport, priority=priority, defaults={"criterion": criterion}
            )


class Migration(migrations.Migration):
    dependencies = [
        ("competitions", "0001_initial"),
        ("sports", "0001_initial"),
    ]

    operations = [migrations.RunPython(seed, migrations.RunPython.noop)]
