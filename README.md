# StudyGraph AI

A source-grounded adaptive study coach for university courses, built as a joint Computer Engineering and
Artificial Intelligence capstone project (2026).

Students ask questions and get answers built **only** from their professor's course material and approved
open sources (OpenStax, Wikipedia), with a citation for every sentence. When nothing supports an answer, the
system says so instead of guessing. It tracks mastery per topic from practice answers and recommends what to
study next. Professors see class-level analytics and build exams; administrators manage users and sources.
Web and mobile. Pilot domain: General Chemistry.

## What it does

| Role | Features |
| --- | --- |
| Student | Cited answers (each sentence linked to its source passage), practice quizzes, per-topic mastery, daily study plan |
| Professor | Class analytics (aggregates only, groups under five hidden), AI exam drafts, exam builder with PDF/DOCX export |
| Admin | Users, external sources and harvest jobs, audit log, LLM usage |

## Status (December 2026)

| Part | State |
| --- | --- |
| Backend API, database, workers, harvesting, auth | Done; 2,745 tests pass |
| AI-1: retrieval, cited chat, quizzes, exam drafts | Merged behind `AI1_PROVIDER`; evaluated: Hit@3 1.00, citation accuracy 97–100% ([docs/ai1-provider.md](docs/ai1-provider.md)) |
| AI-2: mastery (BKT), recommendations, topic extraction | Merged behind provider flags |
| Web app (Next.js) | All three roles on sample data; redesign on `ce2/redesign-foundation` |
| Mobile app (Expo) | All three roles on sample data |
| Live clients | Need the API fixes listed in [docs/backend-handoff.md](docs/backend-handoff.md) |

## Architecture in one picture

```
            web (Next.js)      mobile (Expo)
                   \               /
                    \             /
                   core-api (FastAPI)  ──►  ai-service (FastAPI)
                   /        |      \              |
            Postgres     Redis    worker      (retrieval, LLM,
           (+ pgvector)         (Celery jobs)   mastery, recs)
```

The clients only ever talk to **core-api**. core-api talks to **ai-service**
over the internal contract in `contracts/ai-service.openapi.yaml`.


## Prerequisites

- [Docker](https://docs.docker.com/get-docker/) with Docker Compose, for the backend
- [Node.js](https://nodejs.org/) 20 or newer, for the web and mobile apps
- Python 3.11, only to run the test suites outside Docker

## Try the apps (no backend needed)

Both apps run on built-in sample data by default. Sign in with the Student, Professor or Admin demo account.

```bash
# web: http://localhost:3000
cd apps/web
npm install
npm run dev

# mobile: scan the QR code with Expo Go, or press w for the browser
cd apps/mobile
npm install
npx expo start
```

To use the live backend instead, set `NEXT_PUBLIC_API_MODE=live` and `NEXT_PUBLIC_API_URL=http://localhost:8000`
(web) or `EXPO_PUBLIC_API_MODE=live` and `EXPO_PUBLIC_API_URL=http://<computer-ip>:8000` (mobile).

## Run the backend (Docker)

```bash
git clone https://github.com/sasanshafiei/Study-Grapy-Ai-.git
cd Study-Grapy-Ai-
cp .env.example .env    # then add JWT_SECRET and AI_SERVICE_TOKEN (32+ random characters each)
docker compose up --build
```

Then, in another terminal, create the tables with the Alembic migrations and
check everything is wired:

```bash
docker compose run --rm migrate                  # alembic upgrade head, as the schema owner
docker compose run --rm db-init                  # runtime roles and grants: explicit, after every migration
docker compose up -d                             # restart the API and workers as studygraph_app
docker compose run --rm migrate alembic current  # expect: 0016 (head) for this version
docker compose exec core-api python -m app.ingestion.admin init-storage --database studygraph   # once

curl localhost:8000/health        # core-api process liveness
curl localhost:8000/health/db     # database connectivity and pgvector diagnostic
curl --fail localhost:8000/health/ready  # core-api readiness for traffic
curl localhost:8001/health        # ai-service up
bash infra/dev/smoke.sh           # all of the above and more, read-only: identity, grants, workers, ports
```

Order matters: `migrate` (schema owner) first, then `db-init`, then the runtime services. Until
`db-init` has run on a volume, the API and workers cannot log in as `studygraph_app`; see
[docs/database-security.md](docs/database-security.md). An existing database that holds data is
upgraded as an explicit rollout: back it up first and follow the per-revision notes in
[docs/database-migrations.md](docs/database-migrations.md). Never delete the volume to upgrade.

Compose names the stack's containers and its database and upload volumes after the project: this
folder's name unless `COMPOSE_PROJECT_NAME` is set. Two checkouts under one project name share one
database, and `up` in either replaces the other's containers with its own code. Give the stack whose
data you keep an explicit name in that checkout's untracked `.env` (see [.env.example](.env.example)
and [docs/database-security.md](docs/database-security.md#development-docker-compose)).

| Core API probe | Meaning |
| --- | --- |
| `GET /health` | Returns 200 when the HTTP process can respond. It makes no dependency calls. Use it for liveness. |
| `GET /health/db` | Returns 200 when the database queries succeed, with `pgvector_installed` set to true or false. It can return 200 on older revisions. A database query failure returns the existing generic 500. |
| `GET /health/ready` | Returns 200 with `{"status":"ready"}` when the app's database connection uses the public schema, pgvector is installed there, and `public.alembic_version` contains exactly the required revision. Connection, query, extension and compatibility failures return 503 with code `not_ready`. Both responses use `Cache-Control: no-store`. |

Compose probes the core API through `/health/ready`. The PostgreSQL service uses `pg_isready`
for database startup. Core readiness checks the recorded migration revision on every request.
It performs no migrations or table-by-table drift audit. Redis delivery, upload storage and AI
providers have feature-specific checks. Their availability does not gate core traffic.
The API role needs usage on `public` and read access to `public.alembic_version`.
The probe sets a two-second SQL statement timeout. Connection and pool acquisition use the
application engine's settings. Configure deployment connection and probe timeouts accordingly.

The document workers (`worker`, `worker-maintenance`) exit until the schema
is at head; restart them after migrating (`docker compose up -d`). Redis is not
published on the host (the workers trust what it hands them); see
[docs/document-processing.md](docs/document-processing.md). The index worker
(`worker-index`) claims nothing while `INDEXING_ENABLED` is false (the default); the
proposed AI indexing interface is in
[docs/ai-indexing-integration.md](docs/ai-indexing-integration.md).

Interactive API docs: http://localhost:8000/docs and http://localhost:8001/docs. Both services are
published on `127.0.0.1` only, so they are reachable from this machine and not from other devices on
the network.

Browsers may call core-api cross-origin only from the exact origins in `CORS_ALLOWED_ORIGINS`
(Compose allows the web dev server, `http://localhost:3000`; the default is same-origin only).
Staging and production must list their https origins; see
[docs/frontend-exam-adaptation.md](docs/frontend-exam-adaptation.md#browser-origins-and-readable-headers).

The old `python init_db.py` step is deprecated and no longer creates tables. If
your database was created with it, adopt it instead of re-running anything; see
[docs/database-migrations.md](docs/database-migrations.md). That document also
covers writing migrations and running the migration tests
(`services/core-api/scripts/test_migrations.sh`).

## Run the tests

```bash
# AI service, contracts and evaluation harnesses
pip install -r services/ai-service/requirements-dev.txt
(cd services/ai-service && python -m pytest -q)
pip install -r services/core-api/requirements-dev.txt -r contracts/requirements-test.txt
PYTHONPATH=services/core-api python -m pytest -q contracts/tests

# core-api: needs a disposable PostgreSQL with pgvector (never a real database);
# see docs/database-migrations.md for TEST_DATABASE_URL and TEST_DATABASE_TOKEN
(cd services/core-api && python -m pytest -q)

# web and mobile
(cd apps/web && npx tsc --noEmit && npm run lint && npm run build)
(cd apps/mobile && npx tsc --noEmit)
```

GitHub Actions runs the backend, AI-service and contract suites on every pull request.

## Repo layout

```
apps/
  web/            Next.js web app, three roles ................ CE-2
  mobile/         Expo mobile app, three roles ................ CE-3
services/
  core-api/       FastAPI: auth, courses, documents, chat,
                  quizzes, exams, dashboards, admin ........... CE-1 (auth: CE-3)
  worker/         notes only; Celery workers run from the
                  core-api code and image ..................... CE-1
  ai-service/     AI-1 retrieval and generation; AI-2 mastery,
                  recommendations, topic extraction ........... AI-1, AI-2
packages/
  api-client/     generated from the core API spec ............ CE-2, CE-3
  ui/             shared components and tokens ................ CE-2
contracts/        service contracts and contract tests
eval/             retrieval, mastery and recommendation evaluations with results
infra/            Docker Compose helpers, smoke test, CI
docs/             handoffs, API guides; docs/decisions/ for decision records
```

## Team

| Member | Department | Role |
| --- | --- | --- |
| Muhammed Emir Bakaç | Computer Engineering | CE-1: backend, database, workers, AI-1 provider |
| Sasan Shafieimatanagh | Computer Engineering | CE-2: web application, project set-up |
| Kutay Baydemir | Computer Engineering | CE-3: authentication, CI, mobile application |
| Hasan Alothman | Artificial Intelligence | AI-1: retrieval prototype |
| Mohammed Elfateh Habhouba | Artificial Intelligence | AI-2: mastery model, recommendations, topic extraction |

Advisors: Prof. Gunet Eroglu (Computer Engineering), Prof. Ahmet Sayar (Artificial Intelligence).

## Documentation

- [docs/backend-handoff.md](docs/backend-handoff.md): fresh-clone setup, activation order, endpoints, open client fixes
- [docs/ai1-provider.md](docs/ai1-provider.md): retrieval and generation settings and evaluation
- [docs/ai2-mastery-provider.md](docs/ai2-mastery-provider.md): mastery model and its activation
- [docs/database-security.md](docs/database-security.md) and [docs/database-migrations.md](docs/database-migrations.md)
- [docs/demo-seed.md](docs/demo-seed.md): demo data
- API guides for courses, documents, chat, quizzes, exams, dashboards and admin are in [docs/](docs/)

See `CONTRIBUTING.md` for the branch and pull-request rules.
