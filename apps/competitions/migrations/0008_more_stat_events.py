"""More actions a reporter can log, so the match and player stats can show more.

Football: shots (on and off target), goalkeeper saves, corners, fouls and offsides.
A goal also counts as a shot on target in the stats, so it isn't logged twice.

Basketball: misses (for shooting percentages), rebounds, steals, blocks and
turnovers, and an assist on 2- and 3-point baskets.
"""

from django.db import migrations

NEW = {
    "football": [
        dict(code="SHOT_ON_TARGET", name="Shot on target", player_required=True),
        dict(code="SHOT_OFF_TARGET", name="Shot off target", player_required=True),
        dict(code="SAVE", name="Save", player_required=True),
        dict(code="CORNER", name="Corner"),
        dict(code="FOUL", name="Foul", player_required=True),
        dict(code="OFFSIDE", name="Offside", player_required=True),
    ],
    "basketball": [
        dict(code="FT_MISSED", name="Free throw missed", player_required=True),
        dict(code="MISS_2", name="2-pointer missed", player_required=True),
        dict(code="MISS_3", name="3-pointer missed", player_required=True),
        dict(code="OFF_REBOUND", name="Offensive rebound", player_required=True),
        dict(code="DEF_REBOUND", name="Defensive rebound", player_required=True),
        dict(code="STEAL", name="Steal", player_required=True),
        dict(code="BLOCK", name="Block", player_required=True),
        dict(code="TURNOVER", name="Turnover", player_required=True),
    ],
}


def forward(apps, schema_editor):
    Sport = apps.get_model("sports", "Sport")
    EventType = apps.get_model("sports", "EventType")
    for slug, types in NEW.items():
        sport = Sport.objects.filter(slug=slug).first()
        if sport is None:
            continue
        for et in types:
            et = dict(et)
            EventType.objects.get_or_create(sport=sport, code=et.pop("code"), defaults=et)
    EventType.objects.filter(sport__slug="basketball", code__in=["POINTS_2", "POINTS_3"]) \
        .update(related_player_role="ASSIST")


def backward(apps, schema_editor):
    EventType = apps.get_model("sports", "EventType")
    EventType.objects.filter(sport__slug="basketball", code__in=["POINTS_2", "POINTS_3"]) \
        .update(related_player_role="NONE")


class Migration(migrations.Migration):
    dependencies = [("competitions", "0007_player_required_events")]

    operations = [migrations.RunPython(forward, backward)]
