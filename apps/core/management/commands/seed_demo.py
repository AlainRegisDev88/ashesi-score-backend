"""Fill an empty database with realistic demo data for frontend work and API testing.

    python manage.py seed_demo                 # password defaults to "ashesi-demo-2026"
    python manage.py seed_demo --password X

Creates staff accounts for every role, venues, 4 football + 4 basketball + 4 volleyball teams
with squads, one league per sport with finished results, a football match that is LIVE right
now with a running clock, a volleyball match LIVE in its 4th set, upcoming fixtures, a
two-legged knockout cup, news and awards. All match data
goes through the same services the API uses, so scores, stats and the audit log are consistent.
"""

import datetime as dt
import random

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify

from accounts.models import User
from competitions.models import (
    Competition,
    CompetitionStage,
    CompetitionTeam,
    KnockoutTie,
    RankingRule,
)
from content.models import Award, NewsArticle
from matches import services, sets
from matches.models import Match, MatchClock, MatchReporter, Venue
from sports.models import RULE_FIELDS, EventType, Position, Sport
from teams.models import Manager, Player, SquadMembership, Team

FIRST = ["Kwame", "Ama", "Kofi", "Esi", "Yaw", "Akosua", "Kojo", "Abena", "Kwesi", "Adwoa",
         "Jean", "Aline", "Eric", "Grace", "Chidi", "Ngozi", "Tendai", "Wanjiru", "Moussa", "Fatou",
         "Samuel", "Linda", "David", "Ruth", "Emmanuel", "Joy", "Patrick", "Faith"]
LAST = ["Mensah", "Owusu", "Boateng", "Asante", "Nkrumah", "Addo", "Osei", "Darko", "Uwase",
        "Habimana", "Okafor", "Moyo", "Kamau", "Diallo", "Traore", "Agyeman", "Tetteh", "Quaye"]

FOOTBALL_TEAMS = ["Ashesi Lions", "Eagles FC", "Hilltop United", "Berekuso Rangers"]
BASKETBALL_TEAMS = ["Ashesi Ballers", "Court Kings", "Hoop Dreams", "Slam Squad"]
VOLLEYBALL_TEAMS = ["Spike Force", "Net Ninjas", "Block Party", "Dig Deep"]
RALLY_KINDS = (["ATTACK_KILL"] * 6 + ["POINT"] + ["ACE", "BLOCK", "BLOCK", "ATTACK_ERROR",
                                                    "SERVICE_ERROR", "ERROR"])
LOSER_ERRORS = {"ATTACK_ERROR", "SERVICE_ERROR", "ERROR"}


class Command(BaseCommand):
    help = "Seed an empty database with demo teams, matches, a live game, news and awards."

    def add_arguments(self, parser):
        parser.add_argument("--password", default="ashesi-demo-2026",
                            help="Password for every demo account.")
        parser.add_argument("--force", action="store_true",
                            help="Allow running with DEBUG off (never on real production data).")

    def handle(self, *args, **opts):
        if not settings.DEBUG and not opts["force"]:
            raise CommandError("DEBUG is off. Demo data is for development; pass --force to insist.")
        if Team.objects.exists() or User.objects.filter(email__endswith="@demo.ashesiscore").exists():
            raise CommandError("The database already has teams. seed_demo only runs on an empty database.")
        self.rng = random.Random(2026)
        self.used_slugs = set()
        self.rosters = {}
        with transaction.atomic():
            self.seed(opts["password"])
        self.stdout.write(self.style.SUCCESS("Demo data created."))
        self.stdout.write(f"Accounts (password: {opts['password']}):")
        for u in User.objects.filter(email__endswith="@demo.ashesiscore").order_by("role", "email"):
            sport = f" ({u.sport.name})" if u.sport_id else ""
            self.stdout.write(f"  {u.role:<12} {u.email}{sport}")

    # ------------------------------------------------------------------ helpers

    def user(self, email, role, sport, password, first, last):
        return User.objects.create_user(email=email, password=password, role=role, sport=sport,
                                        first_name=first, last_name=last)

    def unique_slug(self, text):
        base = slugify(text)
        slug, n = base, 2
        while slug in self.used_slugs:
            slug, n = f"{base}-{n}", n + 1
        self.used_slugs.add(slug)
        return slug

    def team(self, sport, name, size, admin):
        team = Team.objects.create(sport=sport, name=name, short_name=name.split()[-1][:3].upper()
                                   if len(name.split()) > 1 else name[:3].upper(), slug=slugify(name))
        Manager.objects.create(first_name=self.rng.choice(FIRST), last_name=self.rng.choice(LAST), team=team)
        positions = list(Position.objects.filter(sport=sport))
        roster = []
        for i in range(size):
            first, last = self.rng.choice(FIRST), self.rng.choice(LAST)
            player = Player.objects.create(first_name=first, last_name=last,
                                           slug=self.unique_slug(f"{first} {last}"))
            position = positions[0] if i == 0 and sport.slug == "football" else positions[i % len(positions)]
            SquadMembership.objects.create(player=player, team=team, sport=sport, position=position,
                                           jersey_number=i + 1, start_date=dt.date(2026, 1, 15),
                                           created_by=admin)
            roster.append(player)
        self.rosters[team.id] = roster
        return team

    def competition(self, sport, name, ctype, start, end, **rules):
        data = {f: getattr(sport, f) for f in RULE_FIELDS}
        data.update(rules)
        comp = Competition.objects.create(
            sport=sport, name=name, competition_type=ctype, start_date=start, end_date=end,
            status=Competition.Status.ONGOING, points_for_win=sport.points_for_win,
            points_for_draw=sport.points_for_draw, points_for_narrow_win=sport.points_for_narrow_win,
            points_for_narrow_loss=sport.points_for_narrow_loss, **data)
        for r in RankingRule.objects.filter(sport=sport):
            RankingRule.objects.create(competition=comp, priority=r.priority, criterion=r.criterion)
        return comp

    def match(self, home, away, venue, admin, comp, when, reporter=None, **extra):
        source = comp or home.sport
        rules = {f: getattr(source, f) for f in RULE_FIELDS}
        rules.update({k: extra.pop(k) for k in list(extra) if k in RULE_FIELDS})
        m = Match.objects.create(sport=home.sport, competition=comp, home_team=home, away_team=away,
                                 venue=venue, scheduled_at=when, created_by=admin, **rules, **extra)
        if reporter:
            MatchReporter.objects.create(match=m, user=reporter, assigned_by=admin)
        return m

    def lineups(self, user, match):
        n = match.sport.starters_count
        for team in (match.home_team, match.away_team):
            entries = [{"player": p, "is_starter": i < n} for i, p in enumerate(self.rosters[team.id])]
            services.set_lineup(user, match.pk, team, entries)

    def score_event(self, user, match, team, period, seconds):
        sport = match.sport
        if sport.slug == "football":
            et = self.events["football"]["GOAL"]
            scorer = self.rng.choice(self.rosters[team.id][5:11])
            assist = self.rng.choice([p for p in self.rosters[team.id][1:11] if p != scorer] + [None])
        else:
            et = self.rng.choice([self.events["basketball"][c] for c in ("POINTS_1", "POINTS_2", "POINTS_2",
                                                                          "POINTS_3")])
            scorer, assist = self.rng.choice(self.rosters[team.id][:5]), None
        services.create_event(user, match.pk, {"event_type": et, "team": team, "player": scorer,
                                               "related_player": assist, "period": period,
                                               "clock_seconds": seconds})

    def rally(self, user, match, winner):
        """One volleyball rally won by `winner`: a kill, ace, block, plain point or the other side's error."""
        loser = match.away_team if winner.id == match.home_team_id else match.home_team
        ev = self.events["volleyball"]
        on_court = {t.id: self.rosters[t.id][:6] for t in (winner, loser)}
        # Rally actions that score nothing: a good reception and a dig or two.
        if self.rng.random() < 0.35:
            receiver = self.rng.choice([winner, loser])
            services.create_event(user, match.pk, {"event_type": ev["RECEPTION"], "team": receiver,
                                                   "player": self.rng.choice(on_court[receiver.id][1:])})
        if self.rng.random() < 0.3:
            digger = self.rng.choice([winner, loser])
            services.create_event(user, match.pk, {"event_type": ev["DIG"], "team": digger,
                                                   "player": self.rng.choice(on_court[digger.id][1:])})
        kind = self.rng.choice(RALLY_KINDS)
        team = loser if kind in LOSER_ERRORS else winner
        player = None if kind == "POINT" else self.rng.choice(on_court[team.id][1:])
        setter = on_court[team.id][0] if kind == "ATTACK_KILL" and self.rng.random() < 0.8 else None
        services.create_event(user, match.pk, {"event_type": ev[kind], "team": team, "player": player,
                                               "related_player": setter})

    def rallies(self, user, match, home_points, away_points):
        """Play out one set score in a random order that only ends the set on its last rally."""
        match.refresh_from_db()
        period = match.home_score + match.away_score + 1
        home, away = match.home_team, match.away_team
        left = {home.id: home_points, away.id: away_points}
        h = a = 0
        for i in range(home_points + away_points):
            last = i == home_points + away_points - 1
            options = [t for t in (home, away) if left[t.id] and (last or not sets.set_is_won(
                match, period, h + (t is home), a + (t is away)))]
            team = self.rng.choice(options or [t for t in (home, away) if left[t.id]])
            left[team.id] -= 1
            h, a = h + (team is home), a + (team is away)
            self.rally(user, match, team)

    def play_sets(self, user, match):
        """Random sets until a team has won the match."""
        home_bias = self.rng.uniform(0.35, 0.65)
        need = match.sets_to_win
        while max(match.home_score, match.away_score) < need:
            period = match.home_score + match.away_score + 1
            target = match.set_target(period)
            home_wins = self.rng.random() < home_bias
            loser_points = self.rng.randint(target // 2, target - 2)
            if self.rng.random() < 0.2:  # deuce
                loser_points = target - 1 + self.rng.randint(0, 3)
            win_points = max(target, loser_points + 2)
            if home_wins:
                self.rallies(user, match, win_points, loser_points)
            else:
                self.rallies(user, match, loser_points, win_points)
            match.refresh_from_db()

    def play(self, user, match, finish=True):
        """Play a match through the API services: lineups, live, events, full time."""
        self.lineups(user, match)
        services.change_status(user, match.pk, Match.Status.LIVE)
        sport = match.sport
        if sport.uses_sets:
            self.play_sets(user, match)
        elif sport.slug == "football":
            for period in (1, 2):
                for team in (match.home_team, match.away_team):
                    for _ in range(self.rng.choice([0, 0, 1, 1, 2])):
                        self.score_event(user, match, team, period, self.rng.randint(60, 2690))
            card_team = self.rng.choice([match.home_team, match.away_team])
            services.create_event(user, match.pk, {
                "event_type": self.events["football"]["YELLOW_CARD"], "team": card_team,
                "player": self.rng.choice(self.rosters[card_team.id][1:11]), "period": 2,
                "clock_seconds": self.rng.randint(100, 2600)})
            sub_team = match.home_team
            services.create_event(user, match.pk, {
                "event_type": self.events["football"]["SUBSTITUTION"], "team": sub_team,
                "player": self.rosters[sub_team.id][10], "related_player": self.rosters[sub_team.id][11],
                "period": 2, "clock_seconds": 1500})
        else:
            for period in range(1, 5):
                for team in (match.home_team, match.away_team):
                    for _ in range(self.rng.randint(5, 9)):
                        self.score_event(user, match, team, period, self.rng.randint(5, 595))
            match.refresh_from_db()
            if match.home_score == match.away_score:  # no draws in basketball: play overtime
                self.score_event(user, match, match.home_team, 5, 120)
        if finish:
            services.change_status(user, match.pk, Match.Status.FINISHED)

    # ------------------------------------------------------------------ seed

    def seed(self, password):
        football = Sport.objects.get(slug="football")
        basketball = Sport.objects.get(slug="basketball")
        volleyball = Sport.objects.get(slug="volleyball")
        self.events = {s.slug: {e.code: e for e in EventType.objects.filter(sport=s)}
                       for s in (football, basketball, volleyball)}

        sup = self.user("super@demo.ashesiscore", "SUPER_ADMIN", None, password, "Super", "Admin")
        fb_admin = self.user("football.admin@demo.ashesiscore", "ADMIN", football, password, "Kofi", "Admin")
        bb_admin = self.user("basketball.admin@demo.ashesiscore", "ADMIN", basketball, password,
                             "Esi", "Admin")
        fb_rep = self.user("football.reporter@demo.ashesiscore", "REPORTER", football, password,
                           "Yaw", "Reporter")
        bb_rep = self.user("basketball.reporter@demo.ashesiscore", "REPORTER", basketball, password,
                           "Ama", "Reporter")
        vb_admin = self.user("volleyball.admin@demo.ashesiscore", "ADMIN", volleyball, password,
                             "Kojo", "Admin")
        vb_rep = self.user("volleyball.reporter@demo.ashesiscore", "REPORTER", volleyball, password,
                           "Abena", "Reporter")

        pitch = Venue.objects.create(name="Ashesi Main Pitch", slug="ashesi-main-pitch", capacity=800,
                                     description="Full-size grass pitch on the Berekuso campus.")
        court = Venue.objects.create(name="Ashesi Sports Court", slug="ashesi-sports-court", capacity=300,
                                     description="Outdoor hard court.")

        fb_teams = [self.team(football, n, 16, sup) for n in FOOTBALL_TEAMS]
        bb_teams = [self.team(basketball, n, 10, sup) for n in BASKETBALL_TEAMS]
        vb_teams = [self.team(volleyball, n, 9, sup) for n in VOLLEYBALL_TEAMS]

        now = timezone.now()
        fb_league = self.competition(football, "Ashesi Football League 2026", "LEAGUE",
                                     dt.date(2026, 9, 1), dt.date(2027, 4, 30))
        bb_league = self.competition(basketball, "Ashesi Basketball League 2026", "LEAGUE",
                                     dt.date(2026, 9, 1), dt.date(2027, 4, 30))
        vb_league = self.competition(volleyball, "Ashesi Volleyball League 2026", "LEAGUE",
                                     dt.date(2026, 9, 1), dt.date(2027, 4, 30))
        for comp, teams in ((fb_league, fb_teams), (bb_league, bb_teams), (vb_league, vb_teams)):
            for t in teams:
                CompetitionTeam.objects.create(competition=comp, team=t)

        # Round-robin: two rounds finished, one in progress / upcoming.
        rounds = [[(0, 1), (2, 3)], [(1, 2), (3, 0)], [(0, 2), (1, 3)]]
        for comp, teams, venue, admin, rep in ((fb_league, fb_teams, pitch, fb_admin, fb_rep),
                                               (bb_league, bb_teams, court, bb_admin, bb_rep),
                                               (vb_league, vb_teams, court, vb_admin, vb_rep)):
            for r, pairs in enumerate(rounds[:2]):
                for i, (h, a) in enumerate(pairs):
                    when = now - dt.timedelta(days=14 - 7 * r, hours=i * 3)
                    m = self.match(teams[h], teams[a], venue, admin, comp, when, rep)
                    self.play(rep, m)
            for i, (h, a) in enumerate(rounds[2]):
                self.match(teams[h], teams[a], venue, admin, comp, now + dt.timedelta(days=3, hours=i * 3), rep)

        # A football match that is live right now, 2nd half under way.
        live = self.match(fb_teams[0], fb_teams[3], pitch, fb_admin, None, now - dt.timedelta(minutes=70),
                          fb_rep)
        self.lineups(fb_rep, live)
        services.change_status(fb_rep, live.pk, Match.Status.LIVE)
        self.score_event(fb_rep, live, fb_teams[0], 1, 1320)
        self.score_event(fb_rep, live, fb_teams[3], 2, 400)
        clock = MatchClock.objects.get(match=live)
        clock.current_period = 2
        clock.accumulated_seconds = 0
        clock.is_running = True
        clock.last_started_at = now - dt.timedelta(minutes=16)
        clock.save()

        # A volleyball match live in its 4th set: 2-1 in sets, 14-10 in set 4.
        vb_live = self.match(vb_teams[0], vb_teams[1], court, vb_admin, None,
                             now - dt.timedelta(minutes=75), vb_rep)
        self.lineups(vb_rep, vb_live)
        services.change_status(vb_rep, vb_live.pk, Match.Status.LIVE)
        for home_points, away_points in ((25, 21), (22, 25), (25, 19), (14, 10)):
            self.rallies(vb_rep, vb_live, home_points, away_points)

        # A SCORE_ONLY friendly in basketball, today, unassigned (shows on the dashboard).
        self.match(bb_teams[0], bb_teams[2], court, bb_admin, None, now + dt.timedelta(hours=5),
                   coverage_tier="SCORE_ONLY")

        # Two-legged knockout cup with a final.
        cup = self.competition(football, "Ashesi Cup 2026", "CUP", dt.date(2026, 10, 1),
                               dt.date(2026, 12, 20), extra_time_enabled=True, shootout_enabled=True)
        for t in fb_teams:
            CompetitionTeam.objects.create(competition=cup, team=t)
        semis = CompetitionStage.objects.create(competition=cup, name="Semi-finals", stage_type="KNOCKOUT",
                                                sequence=1, two_legged=True)
        final_stage = CompetitionStage.objects.create(competition=cup, name="Final", stage_type="KNOCKOUT",
                                                      sequence=2)
        final = KnockoutTie.objects.create(stage=final_stage, slot=1)
        for slot, (h, a), side in ((1, (0, 2), "HOME"), (2, (1, 3), "AWAY")):
            tie = KnockoutTie.objects.create(stage=semis, slot=slot, home_team=fb_teams[h],
                                             away_team=fb_teams[a], advances_to_tie=final,
                                             advances_to_slot=side)
            leg1 = self.match(fb_teams[h], fb_teams[a], pitch, fb_admin, cup, now - dt.timedelta(days=10, hours=slot),
                              fb_rep, stage=semis, knockout_tie=tie, leg_number=1)
            self.play(fb_rep, leg1)
            self.match(fb_teams[a], fb_teams[h], pitch, fb_admin, cup, now + dt.timedelta(days=5, hours=slot),
                       fb_rep, stage=semis, knockout_tie=tie, leg_number=2)

        # News and awards.
        articles = [
            (None, sup, "Welcome to AshesiScore", "Live scores, fixtures and standings for every Ashesi team."),
            (football, fb_rep, "Lions roar in league opener", "A strong start to the football season."),
            (basketball, bb_rep, "Court Kings stay unbeaten", "Another big night on the Ashesi court."),
            (volleyball, vb_rep, "Volleyball league serves off", "Rally scoring comes to AshesiScore."),
        ]
        for sport, author, title, body in articles:
            NewsArticle.objects.create(sport=sport, author=author, title=title, slug=slugify(title), body=body,
                                       status=NewsArticle.Status.PUBLISHED, published_at=now)
        NewsArticle.objects.create(sport=football, author=fb_rep, title="Cup semi-final preview (draft)",
                                   slug="cup-semi-final-preview", body="Coming soon.")
        first_result = Match.objects.filter(competition=fb_league, status=Match.Status.FINISHED).first()
        Award.objects.create(title="Player of the Match", award_type="MATCH", match=first_result,
                             player=first_result.home_team.squad_memberships.first().player, awarded_by=fb_admin)
        Award.objects.create(title="Team of the Month", award_type="COMPETITION", competition=bb_league,
                             team=bb_teams[1], awarded_by=bb_admin)
