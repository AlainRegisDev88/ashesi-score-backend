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
| POST | `auth/login/` | `{email, password}` → `{access, refresh, user}` |
| POST | `auth/refresh/` | `{refresh}` → `{access}` |
| GET | `auth/me/` | current user |
| POST | `auth/change-password/` | `{current_password, new_password}` |

### Reference data (public read, Super Admin write)
| Path | Notes |
|---|---|
| `sports/`, `sports/{slug}/` | detail includes positions, event types, ranking templates |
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
| `GET competitions/{id}/top-scorers/?limit=` | |
| `PUT competitions/{id}/ranking-rules/` | `{criteria: ["POINTS", "HEAD_TO_HEAD_POINTS", ...]}` |
| `competition-teams/` | register / unregister teams |
| `stages/`, `stage-groups/`, `stage-group-teams/`, `knockout-ties/` | bracket builder |
| `ranking-rules/` | sport templates (Super Admin) or competition rows |
| `GET top-scorers/?sport=&competition=` | |

### Matches
| Method | Path | Who | Notes |
|---|---|---|---|
| GET | `matches/` | public | filters: `sport, competition, status (comma list), team, venue, date, date_from, date_to, friendly=true/false, stage, group, knockout_tie, assigned=me`; `ordering=-scheduled_at` |
| GET | `matches/{id}/` | public | shape depends on `coverage_tier` (below) |
| POST/PATCH/DELETE | `matches/`, `matches/{id}/` | Admin | rules default from competition/sport; editable until kick-off; `reporters: [user ids]` |
| POST | `matches/{id}/status/` | Reporter (LIVE, FINISHED) / Admin (POSTPONED, CANCELLED, SCHEDULED) | `{status, scheduled_at?}` |
| GET/POST | `matches/{id}/clock/` | public / Reporter | `{action: start\|pause\|set\|added_time\|next_period, seconds?}` |
| GET/PUT | `matches/{id}/lineups/` | public / Reporter | `{team, entries: [{player, is_starter, position?, jersey_number?}]}` replaces that team's lineup |
| GET/POST | `matches/{id}/events/` | public / Reporter | `{event_type, team, player?, related_player?, period?, clock_seconds?}`: time defaults to the live clock; `?include_voided=true` |
| POST | `matches/{id}/events/{event_id}/void/` | Reporter | events are never deleted |
| PUT | `matches/{id}/score/` | Reporter (SCORE_ONLY) / Admin (RESULTS_ONLY) | `{home_score, away_score, home_shootout_score?, away_shootout_score?, finish?}` |
| POST / DELETE | `matches/{id}/reporters/`, `matches/{id}/reporters/{user_id}/` | Admin | |

Match detail by coverage tier:

* **FULL_LIVE**: `score`, `clock` (while LIVE), `events` (timeline), `lineups`. The score is always
  recalculated from non-voided events.
* **SCORE_ONLY**: `score`, `lineups`; `events` and `clock` are `null`.
* **RESULTS_ONLY**: `score` is `null` until FINISHED; no lineups/events/clock.

`clock` gives `elapsed_seconds` (within the period), `display_seconds` (counts down for basketball),
`period_label`, `is_running`, `last_started_at` and `server_time`, so the frontend can tick
locally without polling every second. Events carry a `time_label` such as `23'`, `45+2'` or `Q3 04:10`.

### Content and admin
| Path | Notes |
|---|---|
| `news/?sport=<slug\|general>`, `news/{slug}/` | public sees PUBLISHED only; set `status: "PUBLISHED"` to publish |
| `awards/?sport=&player=&team=&competition=&match=` | |
| `users/` | Super Admin; no delete, set `is_active: false` |
| `audit-logs/?entity_type=&entity_id=&user=&action=` | Super Admin, read-only |
| `health/` | |

### Errors

* `400`: validation error, `{field: [messages]}` or `{detail}`. A violated database rule returns
  `{detail, db_error}`.
* `401`: not logged in. `403`: logged in but out of scope (wrong sport, not assigned, finished match).
* `409`: tried to delete something that has history; deactivate, end or cancel it instead.
