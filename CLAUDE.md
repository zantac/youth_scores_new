# Project guide

Egyptian youth football: results, standings, news. Arabic first, English second.

## What is where

| Directory | What | Notes |
|---|---|---|
| `backend/` | Flask API for both products | SQLAlchemy + Alembic, MySQL in production |
| `web/` | youthscores website and admin (Next.js static export) | Also holds Flutter's `index.html` and icons; leave them |
| `lib/`, `android/` | youthscores **Android** app and its admin (Flutter) | Native API client, not a web wrapper |
| `web-tla3bny/` | tla3bny website (Next.js static export) | Web only: there is **no** tla3bny app |

youthscores and tla3bny share the backend but have separate models, logins and
APIs (`backend/app/api/` and `backend/app/api/tla3bny/`). A token from one is not
valid in the other.

## Web and Android together

A youthscores change that users or admins can see goes into `web/` **and** `lib/`
in the **same PR**, without waiting to be asked. If one side can't or shouldn't
change, say why in the PR. Put shared rules in the backend where possible, so they
are written once.

- Android changes reach users only with a Play Store release. Afterwards, raise
  the version in Admin → Content → التطبيق so the app shows its update prompt.
- Photo import (OCR) is web-only.

## Workflow

- `upstream` (`zyadwael2009/youth_scores`) is production; `origin` is the fork.
- Branch from `upstream/main`, never from an old local branch. One topic per PR.
- The owner merges, then redeploys Railway **manually**. Say when a deploy, a
  migration or a page refresh is needed.
- Check the live site at `www.youthscores.org`; the bare domain only redirects.
- Never commit `releases/`, `.env*`, keys or local databases.

## Checks

```bash
cd backend && python -m pytest -q          # needs requirements-dev.txt
cd web && npx tsc --noEmit                 # same in web-tla3bny
flutter analyze && flutter test
```

CI also builds both sites and the Docker image, and runs every migration on MySQL.
Say plainly what was not tested (browser, phone, real notifications).

## Migrations

- Grep existing ids first: a duplicate revision id crashes the deploy.
- Set `down_revision` to a current head; don't add a head. Two exist on purpose,
  and the deploy runs `flask db upgrade heads` (plural).
- **Guard every tla3bny migration** (inspect, return if already there):
  `b7c1d2e3f4a5` builds the tla3bny tables from the *current* models, so on a new
  database later columns already exist.
- Must work on MySQL and SQLite; use batch mode for constraints.

## Rules that are easy to break

- **Saving a result:** a key missing from the body means "leave it", `null` means
  "clear it", and `result_version` refuses stale saves. Each save replaces the
  whole event list.
- **Time:** match dates and times are local Cairo time. Compare with
  `tla3bny_reminders.now_local()`, not UTC.
- **Notifications:** push only on a real change, off the request thread. In
  Flutter never await Firebase or the network before `runApp()`.
- **tla3bny sub-competitions:** resolve by `competition_age_id`, never by age. Two
  can share an age, and teams may play up.
- **tla3bny players:** once approved, the academy can't change profile or papers.
  Organizers approve each player by hand on purpose; don't automate it.
- **Coaches with records** are archived (`end_date`), not deleted.
- **Venues:** link through `venue_id`; never rewrite the typed text.
- **Private uploads** (minors' ID papers) are served only through signed links.

## Conventions

- Comments explain *why*. Match the surrounding style.
- User-facing text is bilingual (`tt('عربي', 'English')`), and layouts are RTL.
- On Windows, don't pass Arabic through shell variables or `python -c`; it becomes
  `?`. Use UTF-8 script files.
