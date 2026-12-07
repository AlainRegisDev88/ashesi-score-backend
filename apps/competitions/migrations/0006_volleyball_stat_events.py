"""Volleyball actions needed for FIVB-style leader rankings.

The setter is recorded as the related player (assist) of an attack kill.
Attack and serve errors give the point to the other team; digs and good
receptions score nothing but feed the diggers and receivers rankings.
"""

from django.db import migrations

NEW = [
    dict(code="ATTACK_ERROR", name="Attack error (point to opponent)", points=1, credits_opponent=True),
    dict(code="SERVICE_ERROR", name="Service error (point to opponent)", points=1,
         credits_opponent=True),
    dict(code="DIG", name="Dig"),
    dict(code="RECEPTION", name="Excellent reception"),
]


def forward(apps, schema_editor):
    Sport = apps.get_model("sports", "Sport")
    EventType = apps.get_model("sports", "EventType")
    sport = Sport.objects.filter(slug="volleyball").first()
    if sport is None:
        return
    EventType.objects.filter(sport=sport, code="ATTACK_KILL").update(related_player_role="ASSIST")
    EventType.objects.filter(sport=sport, code="ERROR").update(name="Other error (point to opponent)")
    for et in NEW:
        et = dict(et)
        EventType.objects.get_or_create(sport=sport, code=et.pop("code"), defaults=et)


class Migration(migrations.Migration):
    dependencies = [("competitions", "0005_seed_volleyball")]

    operations = [migrations.RunPython(forward, migrations.RunPython.noop)]
