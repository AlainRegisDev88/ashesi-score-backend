"""
Load the v1 sports with their positions, event types and ranking-rule
templates (Data Model v2 sections 4.2, 4.4 and 4.7). Safe to run again: it
updates existing rows by slug/code and never deletes anything.

    python manage.py seed_sports
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from competitions.models import RankingRule
from sports.models import EventType, Position, Sport

SPORTS = [
    {
        "slug": "football",
        "fields": {
            "name": "Football",
            "clock_direction": "UP",
            "period_label": "Half",
            "starters_count": 11,
            "points_for_win": 3,
            "points_for_draw": 1,
            "coverage_tier": "FULL_LIVE",
            "period_count": 2,
            "period_length_seconds": 2700,
            "has_stoppage_time": True,
            # Leagues have draws, so extra time and shootouts are off by
            # default; turn them on for a cup when creating it
            # (extra time 900s, max 2 periods, plus a shootout).
            "extra_time_enabled": False,
            "extra_time_period_length_seconds": None,
            "extra_time_max_periods": None,
            "shootout_enabled": False,
        },
        "positions": [
            ("GK", "Goalkeeper"),
            ("DF", "Defender"),
            ("MF", "Midfielder"),
            ("FW", "Forward"),
        ],
        "event_types": [
            # code, name, points, credits_opponent, is_shootout, related_player_role
            ("GOAL", "Goal", 1, False, False, "ASSIST"),
            ("OWN_GOAL", "Own goal", 1, True, False, "NONE"),
            ("YELLOW_CARD", "Yellow card", 0, False, False, "NONE"),
            ("RED_CARD", "Red card", 0, False, False, "NONE"),
            ("SUBSTITUTION", "Substitution", 0, False, False, "PLAYER_IN"),
            ("SHOOTOUT_SCORED", "Shootout - scored", 1, False, True, "NONE"),
            ("SHOOTOUT_MISSED", "Shootout - missed", 0, False, True, "NONE"),
        ],
        "ranking": ["POINTS", "SCORE_DIFFERENCE", "SCORE_FOR", "HEAD_TO_HEAD_POINTS"],
    },
    {
        "slug": "basketball",
        "fields": {
            "name": "Basketball",
            "clock_direction": "DOWN",
            "period_label": "Quarter",
            "starters_count": 5,
            "points_for_win": 2,
            "points_for_draw": None,  # no draws: overtime until there is a winner
            "coverage_tier": "FULL_LIVE",
            "period_count": 4,
            "period_length_seconds": 600,  # the doc allows 600-720s; edit if needed
            "has_stoppage_time": False,
            "extra_time_enabled": True,
            "extra_time_period_length_seconds": 300,
            "extra_time_max_periods": None,  # unlimited
            "shootout_enabled": False,
        },
        "positions": [
            ("PG", "Point guard"),
            ("SG", "Shooting guard"),
            ("SF", "Small forward"),
            ("PF", "Power forward"),
            ("C", "Center"),
        ],
        "event_types": [
            ("POINTS_1", "Free throw", 1, False, False, "NONE"),
            ("POINTS_2", "2-point field goal", 2, False, False, "ASSIST"),
            ("POINTS_3", "3-point field goal", 3, False, False, "ASSIST"),
            ("FOUL", "Foul", 0, False, False, "NONE"),
            ("SUBSTITUTION", "Substitution", 0, False, False, "PLAYER_IN"),
        ],
        # Not specified in the data model; a common basketball order.
        "ranking": ["POINTS", "HEAD_TO_HEAD_POINTS", "SCORE_DIFFERENCE", "SCORE_FOR"],
    },
]


class Command(BaseCommand):
    help = "Create or update the football and basketball sports and their reference data."

    @transaction.atomic
    def handle(self, *args, **options):
        for spec in SPORTS:
            sport, created = Sport.objects.update_or_create(slug=spec["slug"], defaults=spec["fields"])
            for code, name in spec["positions"]:
                Position.objects.update_or_create(sport=sport, code=code, defaults={"name": name})
            for code, name, points, credits_opponent, is_shootout, role in spec["event_types"]:
                EventType.objects.update_or_create(
                    sport=sport,
                    code=code,
                    defaults={
                        "name": name,
                        "points": points,
                        "credits_opponent": credits_opponent,
                        "is_shootout": is_shootout,
                        "related_player_role": role,
                    },
                )
            for priority, criterion in enumerate(spec["ranking"], start=1):
                RankingRule.objects.update_or_create(
                    sport=sport, priority=priority, defaults={"criterion": criterion}
                )
            verb = "Created" if created else "Updated"
            self.stdout.write(self.style.SUCCESS(f"{verb} {sport.name}"))
