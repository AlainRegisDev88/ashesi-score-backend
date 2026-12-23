# AshesiScore backend

Django REST API for AshesiScore, the live scores / fixtures / standings platform for
Ashesi University sports (football and basketball in v1). Design docs (SRD, Data Model
v2.0 + v3.0 Addendum, UI Spec) live in the AshesiScore Google Drive folder.

## Stack

Django 6.1, Django REST Framework, SimpleJWT, PostgreSQL 16 (in every environment: the
squad-membership overlap rule uses a Postgres exclusion constraint), pytest.

## Local setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # then edit DATABASE_URL etc.
createdb ashesiscore            # PostgreSQL must be running
python manage.py migrate        # also seeds Football + Basketball
python manage.py createsuperuser   # becomes a SUPER_ADMIN
python manage.py runserver
```

On Windows, activate with `.venv\Scripts\activate` instead.

### After pulling changes

New code can bring new packages and database migrations. If the server fails to
start with `ModuleNotFoundError` (e.g. `No module named 'PIL'`), or a page errors
about a missing column, run:

```bash
pip install -r requirements.txt
python manage.py migrate
```

Load demo data (empty database only; prints the demo logins):

```bash
python manage.py seed_demo
```

It creates one account per role (password `ashesi-demo-2026` unless you pass `--password`),
4 football and 4 basketball teams with squads, a league per sport with results, a football match
that is LIVE with a running clock, upcoming fixtures, a two-legged cup, news and awards.

Interactive API docs (Swagger) are at <http://localhost:5050/api/v1/docs/>; the raw OpenAPI
schema is at `/api/v1/schema/` (import it into Postman to get a ready-made collection).

### Testing the API with Postman

`postman/AshesiScore.postman_collection.json` is a ready-made match-day walkthrough
(36 requests, 57 checks): public pages, a reporter running the live match (clock, goal,
void, full time), the admin dashboard and bracket, and the super admin audit log. Each
request saves the tokens and ids the next one needs, so nothing has to be typed in.

1. `python manage.py seed_demo` on an empty database, then `python manage.py runserver`.
2. In Postman: **Import** the collection file, then open it and click **Run**.

The run finishes the live match, so reseed (drop and recreate the database, `migrate`,
`seed_demo`) before running it again. From the terminal: `npx newman run postman/AshesiScore.postman_collection.json`.

Run the tests and linter:

```bash
pytest
ruff check .
```

## Project layout

```
config/            settings, root URL router
apps/core          AuditLog, permission rules, pagination, error handling
apps/accounts      User (email login; SUPER_ADMIN / ADMIN / REPORTER + sport)
apps/sports        Sport (+ rules block), Position, EventType
apps/teams         Team, Manager, Player, SquadMembership, transfers, player/team stats
apps/competitions  Competition, CompetitionTeam, RankingRule, stages, groups, knockout ties, standings
apps/matches       Venue, Match, MatchClock, MatchReporter, LineupEntry, MatchEvent, match services
apps/content       NewsArticle, Award
tests/             pytest suite
```

## Roles

| Role | Scope | Can write |
|---|---|---|
| Public | – | nothing (read-only, no login) |
| Reporter | one sport | clock, events, lineups, status (LIVE/FINISHED), score on **assigned** matches; news/awards in their sport |
| Admin | one sport | everything a Reporter can on **any** match of their sport, plus competitions, stages, matches, reporter assignment |
| Super Admin | all | everything, including sports, teams, players, transfers, venues, users, general news, and edits to FINISHED matches |

Every write is recorded in the audit log.

## API

Base URL: `/api/v1/`. JSON only. Authenticated requests send `Authorization: Bearer <access>`.
Lists are paginated (`?page=`, `?page_size=` up to 200) and return `{count, next, previous, results}`.
Wherever `?sport=` is accepted it takes an id or a slug (`football`).

### Auth
| Method | Path | Notes |
|---|---|---|
| POST | `auth/login/` | `{email, password}` → `{access, refresh, user}`; limited to 10 attempts/min per account and per IP |
| POST | `auth/refresh/` | `{refresh}` → `{access}` |
| GET | `auth/me/` | current user |
| POST | `auth/change-password/` | `{current_password, new_password}` → `{access, refresh}`; signs out every other device |

### Reference data (public read, Super Admin write)
| Path | Notes |
|---|---|
| `sports/`, `sports/{slug}/` | detail includes positions, event types, ranking templates. `scoring_mode` is `POINTS` or `SETS`; `has_clock`; set rules (below) |
| `positions/?sport=`, `event-types/?sport=` | |
| `venues/`, `venues/{slug}/` | |
| `teams/?sport=`, `teams/{slug}/` | `GET teams/{slug}/squad/`, `GET teams/{slug}/stats/?competition=` |
| `managers/` | |
| `players/?sport=&team=&position=&search=`, `players/{slug}/` | `GET .../career/`, `GET .../stats/?competition=&team=&include_friendlies=`, `POST .../transfer/ {team, position, jersey_number, start_date}`, `POST .../release/ {sport, end_date}` |
| `squad-memberships/?team=&player=&current=true` | direct corrections; use transfer for moves |

### Competitions (public read, Admin of the sport writes)
| Path | Notes |
|---|---|
| `competitions/?sport=&status=&competition_type=` | create copies rules, points and ranking rules from the sport |
| `competitions/{id}/` | detail includes teams, ranking rules, stages, groups, ties |
| `GET competitions/{id}/standings/` | one table per group, or one league table |
| `GET competitions/{id}/bracket/` | knockout stages → ties → legs, with aggregate scores |
| `GET competitions/{id}/top-scorers/?limit=` | |
| `PUT competitions/{id}/ranking-rules/` | `{criteria: ["POINTS", "HEAD_TO_HEAD_POINTS", ...]}` |
| `competition-teams/` | register / unregister teams |
| `stages/`, `stage-groups/`, `stage-group-teams/`, `knockout-ties/` | bracket builder |
| `ranking-rules/` | sport templates (Super Admin) or competition rows |
| `GET top-scorers/?sport=&competition=` | |
| `GET leaders/?sport=&competition=&category=&limit=` | ranked player categories per sport (below) |
| `GET competitions/{id}/leaders/?category=` | the same, for one competition |

### Matches
| Method | Path | Who | Notes |
|---|---|---|---|
| GET | `matches/` | public | filters: `sport, competition, status (comma list), team, venue, date, date_from, date_to, friendly=true/false, stage, group, knockout_tie, assigned=me`; `ordering=-scheduled_at` |
| GET | `matches/{id}/` | public | shape depends on `coverage_tier` (below) |
| POST/PATCH/DELETE | `matches/`, `matches/{id}/` | Admin | rules default from competition/sport; rules and teams editable until kick-off; `reporters: [user ids]` |
| POST | `matches/{id}/status/` | Reporter (LIVE, FINISHED) / Admin (POSTPONED, CANCELLED, SCHEDULED) | `{status, scheduled_at?}`. A LIVE match can be stopped: POSTPONED keeps its events, score and clock and carries on from there once it is rescheduled and started again; CANCELLED ends it with no result |
| GET/POST | `matches/{id}/clock/` | public / Reporter | `{action: start\|pause\|set\|added_time\|next_period, seconds?}` |
| GET/PUT | `matches/{id}/lineups/` | public / Reporter | `{team, entries: [{player, is_starter, position?, jersey_number?}]}` replaces that team's lineup |
| GET/POST | `matches/{id}/events/` | public / Reporter | `{event_type, team, player?, related_player?, period?, clock_seconds?}`: time defaults to the live clock; `?include_voided=true` |
| POST | `matches/{id}/events/{event_id}/void/` | Reporter | events are never deleted |
| PUT | `matches/{id}/score/` | Reporter (SCORE_ONLY) / Admin (RESULTS_ONLY) | `{home_score, away_score, home_shootout_score?, away_shootout_score?, finish?}`, or `period_scores: [{home, away}, ...]` (set or quarter points; sets won are worked out) |
| PATCH | `matches/{id}/format/` | Admin / assigned Reporter, before kick-off | `{period_count?, set_points_target?, deciding_set_points_target?, set_win_margin?, period_length_seconds?}`, e.g. a best of 3 instead of 5 for one match |
| GET | `matches/{id}/control-panel/` | Reporter | action buttons (grouped scoring / errors / substitutions / other, with `player_required`) and each team's `on_court` and `bench` player grid |
| POST / DELETE | `matches/{id}/reporters/`, `matches/{id}/reporters/{user_id}/` | Admin | |

Match detail by coverage tier:

* **FULL_LIVE**: `score`, `clock` (while LIVE), `events` (timeline), `lineups`. The score is always
  recalculated from non-voided events.
* **SCORE_ONLY**: `score`, `lineups`; `events` and `clock` are `null`.
* **RESULTS_ONLY**: `score` is `null` until FINISHED; no lineups/events/clock.

`clock` gives `elapsed_seconds` (within the period), `display_seconds` (counts down for basketball),
`period_label`, `is_running`, `last_started_at` and `server_time`, so the frontend can tick
locally without polling every second. Events carry a `time_label` such as `23'`, `45+2'` or `Q3 04:10`.

### Set-based sports (volleyball)

A sport with `scoring_mode: SETS` (seeded: Volleyball) plays up to `period_count` sets (best of 5).
A set is won by reaching `set_points_target` (25) with a lead of `set_win_margin` (2); the last set
uses `deciding_set_points_target` (15). The competition sets the default and can be changed per
match before it starts with `PATCH matches/{id}/format/`.

* There is no clock: clock actions are refused, events have a `period` (the set) and no
  `clock_seconds`, and their `time_label` is `Set 3`. The next set starts by itself once one is won.
* `score.home/away` are sets won; `score.unit` is `"sets"`; `score.periods` lists every set
  `{period, label, home, away, is_complete, winner}`, including the set being played.
  Points sports fill `score.periods` too (quarter or half scores).
* Rally actions: `POINT` (team only), `ATTACK_KILL` (setter as `related_player`), `ACE`, `BLOCK`,
  `ATTACK_ERROR` / `SERVICE_ERROR` / `ERROR` / `RED_CARD` (point to the opponent), and `DIG`,
  `RECEPTION`, `YELLOW_CARD`, `SUBSTITUTION` (no point). Points after the match is decided are refused,
  and it can only be finished once a team has won `sets_to_win` sets.
* Tables: 3 points for a 3-0 or 3-1 win, 2 for a 3-2 win, 1 for a 2-3 loss
  (`points_for_narrow_win/loss`), with `set_points_for/against`, `set_ratio` and
  `set_points_ratio` columns (`null` = nothing lost) and `SET_RATIO`, `SET_POINTS_RATIO` tie-breaks.
* Leaders (FIVB style): best scorers (kills + blocks + aces) and attackers (kills, `success_pct`)
  as totals; blockers, servers, setters, diggers and receivers per set played. Player stats give
  `sets_played` instead of minutes.

### Content and admin
| Path | Notes |
|---|---|
| `news/?sport=<slug\|general>`, `news/{slug}/` | public sees PUBLISHED only; set `status: "PUBLISHED"` to publish |
| `awards/?sport=&player=&team=&competition=&match=` | |
| `dashboard/` | Admin (their sport) / Super Admin (`?sport=` optional): live now, today, unassigned matches, recent news |
| `users/` | Super Admin; no delete, set `is_active: false` |
| `audit-logs/?entity_type=&entity_id=&user=&action=` | Super Admin, read-only |
| `health/` | for uptime checks |
| `docs/`, `redoc/`, `schema/` | API documentation |

### Errors

* `400`: validation error, `{field: [messages]}` or `{detail}`. A violated database rule returns
  `{detail, db_error}`.
* `401`: not logged in. `403`: logged in but out of scope (wrong sport, not assigned, finished match).
* `409`: tried to delete something that has history; deactivate, end or cancel it instead.

## Deployment

The repo is ready for any platform that runs a Python web process with a PostgreSQL database
(Render, Railway, Koyeb, Fly.io, a VPS...).

* **Build command:** `./build.sh` (installs packages, collects static files, runs migrations)
* **Start command:** see `Procfile`: `gunicorn config.wsgi`
* **Environment variables:** `DJANGO_SECRET_KEY` (required), `DJANGO_DEBUG=False`,
  `DJANGO_ALLOWED_HOSTS`, `DATABASE_URL`, `CORS_ALLOWED_ORIGINS` (the React app's URL),
  `CSRF_TRUSTED_ORIGINS` (the backend's own https URL, for the admin site), and
  `DATABASE_SSL_REQUIRE=True` if the database needs SSL.
* Login limits (optional): `LOGIN_ACCOUNT_THROTTLE_RATE` (per email) and `LOGIN_THROTTLE_RATE` (per IP),
  both `10/min`. Each web worker counts separately. Set `NUM_PROXIES` to the number of proxies in front
  of the app so the per-IP limit can't be dodged with a made-up `X-Forwarded-For` header.
* First account: set `DJANGO_SUPERUSER_EMAIL` and `DJANGO_SUPERUSER_PASSWORD` and the build creates
  that Super Admin (once), or run `python manage.py createsuperuser` in a shell.
* Demo data (optional): `SEED_DEMO=True` plus `SEED_DEMO_PASSWORD` loads it on the first build.

### Render (one click)

`render.yaml` is a Render Blueprint: a free web service plus a free PostgreSQL database.

**The free database is temporary.** Render makes it inaccessible 30 days after it's created and deletes
it, with all its data, 14 days later ([docs](https://render.com/docs/free)). Before then, upgrade it to a
paid plan or move the data to another PostgreSQL host.

1. On <https://dashboard.render.com>: **New → Blueprint**, connect GitHub, pick this repo and the `main` branch.
2. Fill in the values it asks for (Super Admin email and password; a demo password if you set
   `SEED_DEMO=True`), then **Apply**. The first build takes a few minutes.
3. The API is then at `https://<service-name>.onrender.com/api/v1/` (docs at `/api/v1/docs/`).
   When the frontend is deployed, add its URL to `CORS_ALLOWED_ORIGINS` in the service's Environment tab.

Free-plan notes: the web service sleeps after 15 minutes without traffic (the next request takes
about a minute), and Render's free database expires after 30 days unless upgraded; for a longer-lived
free database, point `DATABASE_URL` at e.g. Neon and set `DATABASE_SSL_REQUIRE=True`.

With `DEBUG` off the app redirects to HTTPS, sets secure cookies and HSTS, and serves static
files itself via WhiteNoise. `python manage.py check --deploy` passes.

GitHub Actions (`.github/workflows/ci.yml`) runs ruff, a migrations check, schema validation and
the full test suite against PostgreSQL on every push.
