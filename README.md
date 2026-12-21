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

## Not done yet

- Role-based permissions: Admin and Reporter sport scoping, assigned-match checks, and Super Admin–only edits of finished matches. For now any logged-in user can write.
- Response shapes from API Contract v2.0, such as the per-coverage-tier match detail.
- Standings, top scorers and player stats endpoints (derived data, section 6).
- Seed data for football and basketball (positions, event types, ranking-rule templates).
