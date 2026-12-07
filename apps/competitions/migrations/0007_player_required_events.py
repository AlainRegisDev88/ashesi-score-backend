"""Mark the actions where the reporter must pick a player (UI: action first, then the player grid)."""

from django.db import migrations

REQUIRED = {
    "football": ["GOAL", "OWN_GOAL", "YELLOW_CARD", "RED_CARD", "SUBSTITUTION",
                 "SHOOTOUT_SCORED", "SHOOTOUT_MISSED"],
    "basketball": ["POINTS_1", "POINTS_2", "POINTS_3", "FOUL", "SUBSTITUTION"],
    "volleyball": ["ATTACK_KILL", "ACE", "BLOCK", "ATTACK_ERROR", "SERVICE_ERROR", "DIG",
                   "RECEPTION", "YELLOW_CARD", "RED_CARD", "SUBSTITUTION"],
}


def forward(apps, schema_editor):
    EventType = apps.get_model("sports", "EventType")
    for slug, codes in REQUIRED.items():
        EventType.objects.filter(sport__slug=slug, code__in=codes).update(player_required=True)


class Migration(migrations.Migration):
    dependencies = [
        ("competitions", "0006_volleyball_stat_events"),
        ("sports", "0003_eventtype_player_required"),
    ]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
