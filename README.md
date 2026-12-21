# ashesi-score-backend

The Django REST backend for AshesiScore, the live scores, fixtures, standings and news platform for Ashesi University sports.

The design follows the project docs: **System Requirements Document (v1)**, **Data Model v2.0** and the **Data Model v3.0 Addendum**.

## Requirements

- Python 3.13+
- PostgreSQL 14+. It is used in development as well as production (Data Model v2, section 1). The schema uses an `EXCLUDE` constraint (the `btree_gist` extension) that SQLite cannot run.

## Setup

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # then edit the values
createdb ashesiscore_db            # or create it in pgAdmin
python manage.py migrate
python manage.py seed_sports       # football + basketball reference data
python manage.py createsuperuser   # asks for email + password
python manage.py runserver
```

The database user needs permission to create the `btree_gist` extension the first time migrations run. The default `postgres` user has it.

## Running tests

```bash
pytest
```

Tests need the `.env` file, or the same variables set in your shell, and a running PostgreSQL. pytest creates and drops its own test database.

## Authentication

Staff log in with email and password, and get a JWT pair back:

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/api/v1/accounts/auth/token/` | `{"email", "password"}` → `{"access", "refresh"}` |
| POST | `/api/v1/accounts/auth/token/refresh/` | new access token |
| GET | `/api/v1/accounts/users/me/` | the logged-in user |

Send `Authorization: Bearer <access>` on write requests. Public pages need no login, and there is no public sign-up. Super Admins create staff accounts.

## API overview

Every app is mounted under `/api/v1/<app>/`: `accounts`, `core`, `sports`, `teams`, `competitions`, `matches`, `content`. Lists are paginated (`?page=`, 25 per page) and accept filters such as `?sport=1&status=LIVE`.

Match behaviour (Data Model v2, sections 4.13–4.17 and 8):

- **Rules block.** When a competition or match is created, any rules fields (`period_length_seconds`, `extra_time_enabled`, …) left out of the request are copied from the sport or competition. Later changes to the parent do not affect existing matches.
- **Status.** Setting a match to `LIVE` stamps `started_at` and, for `FULL_LIVE` coverage, creates its clock. Setting it to `FINISHED` stamps `finished_at`.
- **Scores** are read-only. They are recalculated from non-voided events every time an event is logged, edited or voided, inside one locked transaction. Own goals credit the opponent, and shootout kicks go to the shootout score.
- **Events** are never deleted. Use `POST /matches/events/{id}/void/`.
- **Clock.** `POST /matches/clocks/{match_id}/start/`, `.../pause/` and `.../correct/`. Corrections are written to the audit log.

## Who can do what

These rules come from SRD section 3 and Data Model v2 section 8, as amended by the v3.0 Addendum (12.1).

| Role | Can change |
| --- | --- |
| Public (no login) | Nothing. Can read everything except drafts, users and the audit log. |
| Reporter (one sport) | On matches they are assigned to: events, lineups, the clock, and the match `status` only. Can also publish news and awards for their sport. |
| Admin (one sport) | Competitions of their sport, including teams, stages, groups, ties and ranking rules. Schedules and edits that sport's matches (rules fields only before kickoff) and assigns reporters. Has Reporter powers on every match of the sport. |
| Super Admin | Everything: sports, teams, players, managers, squads, venues, users, ranking-rule templates, general news. The only role that can edit a FINISHED match or delete one. |

Every write is recorded in the audit log (`/api/v1/core/audit-logs/`, Super Admin only). Passwords are never logged. Deleting something that other records point to returns `409`: deactivate, close or cancel it instead.

## Stats (derived, never stored)

| Path | Returns |
| --- | --- |
| `GET /competitions/competitions/{id}/standings/` | League table plus one table per group. Ties are broken by the competition's ranking rules, including head-to-head. |
| `GET /competitions/stage-groups/{id}/standings/` | One group's table |
| `GET /competitions/competitions/{id}/top-scorers/?limit=20` | Goals or points per player. Own goals and shootout kicks are excluded. |
| `GET /teams/players/{slug}/stats/` | Appearances, starts, goals, assists, own goals, minutes played and counts per event type. Filter with `?competition=`, `?team=`, `?sport=` or `?friendlies=false`. |

These count FINISHED matches and non-voided events only. Minutes played assumes a count-up clock that runs from kickoff (football). For count-down sports such as basketball it is `null`.

## Not done yet

- API Contract v2.0 response shapes. So far only the rule that a RESULTS_ONLY match shows null scores until it is finished is applied. The rest needs the contract document.
- Bracket progression: knockout winners are set by hand, as the v3.0 Addendum (12.8) decides for v1.
